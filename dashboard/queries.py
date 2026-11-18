import duckdb


def connect(path):
    return duckdb.connect(path, read_only=True)


def events_by_type(con):
    return con.execute("select dt, event_type, n from events_by_type_day order by dt, event_type").df()


def top_repos(con, limit=20):
    return con.execute("select repo_name, n from top_repos order by n desc, repo_name limit ?", [int(limit)]).df()


def activity_by_hour(con):
    return con.execute("select hour, n from activity_by_hour order by hour").df()
