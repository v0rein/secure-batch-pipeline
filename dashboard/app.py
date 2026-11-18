import os

import duckdb
import streamlit as st

from dashboard import queries

PATH = os.environ.get("WAREHOUSE_PATH", "/data/warehouse.duckdb")

st.set_page_config(page_title="GH Archive", layout="wide")
st.title("GH Archive events")


@st.cache_data(ttl=60)
def _load():
    """Raises on any problem, so only successful loads are cached. Opens read-only and closes at once so the dbt writer is rarely blocked."""
    if not os.path.exists(PATH):
        raise FileNotFoundError
    con = queries.connect(PATH)
    try:
        return {
            "events": queries.events_by_type(con),
            "repos": queries.top_repos(con),
            "hours": queries.activity_by_hour(con),
        }
    finally:
        con.close()


def load():
    try:
        return _load(), None
    except FileNotFoundError:
        return None, "No warehouse yet. Run the gharchive_daily DAG, then refresh."
    except duckdb.CatalogException:
        return None, "Marts not built yet. Wait for the dbt task of the DAG run to finish, then refresh."
    except duckdb.IOException as e:
        if "lock" in str(e).lower():
            return None, "Warehouse busy (a pipeline run is writing). Retry in a moment."
        return None, "Cannot open the warehouse. Check the dashboard container logs."


data, msg = load()
if msg:
    st.info(msg)
    st.stop()
if data["events"].empty:
    st.info("Marts are empty. Wait for a DAG run to finish, then refresh.")
    st.stop()

st.subheader("Events by type per day")
st.line_chart(data["events"].pivot_table(index="dt", columns="event_type", values="n", aggfunc="sum").fillna(0))
st.subheader("Top repos")
st.bar_chart(data["repos"], x="repo_name", y="n", sort="-n")
st.subheader("Activity by hour (UTC)")
st.bar_chart(data["hours"], x="hour", y="n")
