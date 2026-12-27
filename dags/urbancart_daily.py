from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pendulum
from airflow.providers.standard.sensors.python import PythonSensor
from airflow.sdk import DAG, Variable, task
from airflow.sdk.exceptions import AirflowFailException

TASHKENT = pendulum.timezone("Asia/Tashkent")


def _business_date(logical_date) -> dt.date:
    return logical_date.astimezone(TASHKENT).date() - dt.timedelta(days=1)


def _check_sales_ready(**context) -> bool:
    from urbancart import files

    landing_dir = Variable.get("urbancart_landing_dir", default="/opt/airflow/data/landing")
    min_share = float(Variable.get("urbancart_min_store_share", default="0.8"))
    bdate = _business_date(context["logical_date"])
    return files.sales_ready(landing_dir, bdate, min_share)


with DAG(
    dag_id="urbancart_daily",
    schedule="0 6 * * *",
    start_date=pendulum.datetime(2026, 12, 2, tz="Asia/Tashkent"),
    end_date=pendulum.datetime(2026, 12, 15, 6, 0, tz="Asia/Tashkent"),
    catchup=True,
    max_active_runs=1,
    default_args={
        "owner": "data-team",
        "retries": 2,
        "retry_delay": dt.timedelta(minutes=5),
    },
    tags=["urbancart"],
) as dag:
    wait_for_sales = PythonSensor(
        task_id="wait_for_sales",
        python_callable=_check_sales_ready,
        mode="reschedule",
        poke_interval=600,
        timeout=10800,
    )

    @task
    def create_tables() -> None:
        from airflow.providers.postgres.hooks.postgres import PostgresHook
        from urbancart import warehouse

        conn = PostgresHook(postgres_conn_id="urbancart_dw").get_conn()
        try:
            warehouse.create_tables(conn)
        finally:
            conn.close()

    @task
    def load_sales(**context) -> dict:
        from airflow.providers.postgres.hooks.postgres import PostgresHook
        from urbancart import files, transform, warehouse

        landing_dir = Variable.get("urbancart_landing_dir", default="/opt/airflow/data/landing")
        bdate = _business_date(context["logical_date"])

        expected = set(files.expected_stores(landing_dir, bdate))
        found = files.list_sales_files(landing_dir, bdate)
        catalog = transform.load_catalog(landing_dir)

        batches = {
            store_id: transform.read_sales_file(path, bdate, catalog)
            for store_id, path in found.items()
            if store_id in expected
        }

        conn = PostgresHook(postgres_conn_id="urbancart_dw").get_conn()
        try:
            warehouse.load_sales(conn, bdate, batches)
        finally:
            conn.close()

        return {
            "business_date": bdate.isoformat(),
            "stores": len(batches),
            "rows_loaded": sum(len(b.rows) for b in batches.values()),
        }

    @task(retries=0)
    def check_quality(**context) -> None:
        from airflow.providers.postgres.hooks.postgres import PostgresHook
        from urbancart import warehouse

        max_reject_rate = float(Variable.get("urbancart_max_reject_rate", default="0.05"))
        bdate = _business_date(context["logical_date"])

        conn = PostgresHook(postgres_conn_id="urbancart_dw").get_conn()
        try:
            problems = warehouse.check_quality(conn, bdate, max_reject_rate)
        finally:
            conn.close()

        if problems:
            raise AirflowFailException(f"Quality gate failed for {bdate}: {', '.join(problems)}")

    @task
    def build_daily_summary(**context) -> None:
        from airflow.providers.postgres.hooks.postgres import PostgresHook
        from urbancart import warehouse

        bdate = _business_date(context["logical_date"])
        conn = PostgresHook(postgres_conn_id="urbancart_dw").get_conn()
        try:
            warehouse.build_daily_summary(conn, bdate)
        finally:
            conn.close()

    @task
    def write_report(**context) -> str:
        from airflow.providers.postgres.hooks.postgres import PostgresHook
        from urbancart import files, report

        landing_dir = Variable.get("urbancart_landing_dir", default="/opt/airflow/data/landing")
        reports_dir = Path(Variable.get("urbancart_reports_dir", default="/opt/airflow/reports"))
        bdate = _business_date(context["logical_date"])

        expected = files.expected_stores(landing_dir, bdate)
        found = files.list_sales_files(landing_dir, bdate)

        conn = PostgresHook(postgres_conn_id="urbancart_dw").get_conn()
        try:
            data = report.build_report(conn, bdate, expected, found)
        finally:
            conn.close()

        reports_dir.mkdir(parents=True, exist_ok=True)
        out_path = reports_dir / f"{bdate.isoformat()}.json"
        out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return str(out_path)

    [wait_for_sales, create_tables()] >> load_sales() >> check_quality() >> build_daily_summary() >> write_report()
