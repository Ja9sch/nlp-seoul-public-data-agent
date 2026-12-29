# Data sources

The agent answers questions over one SQLite database, `seoul.db`, built from the files below.
Search each identifier on the named portal to find the dataset.

| Table | Content | Source | Identifier |
|---|---|---|---|
| `rent` (and hidden `rent_raw`) | Real estate lease contracts, 2011 to 2025 | Seoul Open Data Plaza (data.seoul.go.kr) | OA-21276 |
| `park` | Individual parks, self-reported per district | Public Data Portal (data.go.kr) | 15012890 |
| `park_stat` | Park totals per district, compiled by the city | Seoul Open Data Plaza | DT201004O090019 |
| `station` | Urban rail stations (file `전체_도시철도역사정보.xlsx`, sheet `표준데이터 역사`) | Seoul Open Data Plaza (data.seoul.go.kr) | OA-12035 |
| `population` | Registered population by district, year, age band and type | KOSIS | DT_201003_A010006 (orgId 201) |
| `crime` | Five major crimes by district and year | Seoul Open Data Plaza | DT201004L030001 |

The reference date (`데이터기준일자`) in the station file differs between stations.

## Terms of use

The data files are not included in this repository. Each dataset is available
from the portal named above, and its terms of use are those stated on the
dataset page. The terms were not reviewed for this repository. Please check
them before reusing the data.

| Table | Link | Downloaded |
|---|---|---|
| `rent` | https://data.seoul.go.kr/dataList/OA-21276/S/1/datasetView.do | 19 October 2026 |
| `park` | https://www.data.go.kr/data/15012890/standard.do | 20 October 2026 |
| `park_stat` | https://data.seoul.go.kr/dataList/DT201004O090019/S/2/datasetView.do | 20 October 2026 |
| `station` | https://data.seoul.go.kr/dataList/OA-12035/S/1/datasetView.do | 20 October 2026 |
| `population` | KOSIS, table DT_201003_A010006 (organization ID 201), https://kosis.kr | 21 October 2026 |
| `crime` | https://data.seoul.go.kr/dataList/DT201004L030001/S/2/datasetView.do | 20 October 2026 |
