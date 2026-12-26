"""Collect the sample graph and tables that the reference examples use, from the documentation itself."""
import json, re, sys
from pathlib import Path
D = Path(sys.argv[1])
setup = (D / "graph/set-up.md").read_text()
sql = [re.sub(r"(?m)^    ", "", b) for b in re.findall(r"    ```sql\n(.*?)\n    ```", setup, re.S)]
ddl = [s.strip() for s in next(b for b in sql if "CREATE TABLE Person" in b).split(";") if s.strip()]
dml = [s.strip() for s in next(b for b in sql if "INSERT INTO Account" in b).split(";") if s.strip()]
dml.sort(key=lambda s: "INTO Account\n" not in s and "INTO Person\n" not in s)
q = (D / "reference/standard-sql/query-syntax.md").read_text()
types = {"Roster": "LastName STRING(MAX), SchoolID INT64", "PlayerStats": "LastName STRING(MAX), OpponentID INT64, PointsScored INT64",
         "TeamMascot": "SchoolID INT64, Mascot STRING(MAX)"}
for t, c in types.items():
    body = re.search(rf"WITH {t} AS\n \((.*?)\)\nSELECT \* FROM {t}\n", q, re.S)[1]
    names = [x.split()[0] for x in c.split(", ")]
    ddl.append(f"CREATE TABLE {t} ({c}) PRIMARY KEY ({', '.join(names[:2])})")
    dml.append(f"INSERT INTO {t} ({', '.join(names)}) {body}")
p = (D / "reference/standard-sql/pipe-syntax-guide.md").read_text()
ddl.append(re.search(r"CREATE TABLE Produce\(.*?\) PRIMARY KEY \(item, sales\)", p, re.S)[0])
dml.append(re.search(r"INSERT INTO Produce .*?\)(?=;)", p, re.S)[0])
Path(sys.argv[2]).write_text(json.dumps({"ddl": ddl, "dml": dml}, indent=1))
print(len(ddl), len(dml))
