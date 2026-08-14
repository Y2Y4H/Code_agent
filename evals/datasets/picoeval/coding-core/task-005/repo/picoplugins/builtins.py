def csv_export(rows):
    return ",".join(str(row) for row in rows)

def json_export(rows):
    return "[" + ",".join(str(row) for row in rows) + "]"
