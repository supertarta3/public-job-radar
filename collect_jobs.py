import os
import json
import time
import hashlib
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

from pathlib import Path
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
TODAY = NOW.date()

DATA_DIR = Path("docs/data")

ALIO_KEY = os.environ["ALIO_API_KEY"]
CLEANEYE_KEY = os.environ["CLEANEYE_API_KEY"]

ALIO_URL = (
    "https://apis.data.go.kr/1051000/recruitment/list"
)

CLEANEYE_URL = (
    "https://apis.data.go.kr/B551982/"
    "openApiEmployInfo/openXmlEmployInfo"
)

SIDO_URL = (
    "https://apis.data.go.kr/B551982/"
    "openApiSidoCd3/openXmlSidoCd2"
)


def fetch(url, params):
    query = urllib.parse.urlencode(params)

    for attempt in range(3):
        try:
            with urllib.request.urlopen(
                url + "?" + query,
                timeout=60
            ) as response:
                return response.read()

        except Exception as error:
            if attempt == 2:
                raise RuntimeError(
                    f"API request failed: "
                    f"{type(error).__name__}"
                ) from None

            time.sleep(2 ** attempt)


def xml_items(data):
    root = ET.fromstring(data)
    code = root.findtext(".//resultCode")

    message = root.findtext(".//resultMsg") or ""

    if code == "3" and (
        "DATA_ERROR" in message.upper()
        or "NODATA" in message.upper()
        or "NO_DATA" in message.upper()
        or "데이터가 없" in message
        or "데이터 없음" in message
    ):
        print(f"No data returned: {message}")
        return []

    if code != "0":
        raise RuntimeError(
            f"XML API error: {code} - {message}"
        )

    body = root.find(".//items")

    if body is None:
        raise RuntimeError(
            "XML items section missing"
        )

    return [
        {
            child.tag: child.text or ""
            for child in item
        }
        for item in body.findall("item")
    ]


def normalize_date(value):
    text = str(value or "").strip()

    for fmt in (
        "%Y%m%d",
        "%Y-%m-%d",
        "%Y.%m.%d"
    ):
        try:
            return datetime.strptime(
                text, fmt
            ).date().isoformat()
        except ValueError:
            pass

    return ""


def text(value):
    if value is None:
        return ""

    if isinstance(value, list):
        return ", ".join(map(str, value))

    return str(value).strip()


def get_regions():
    rows = xml_items(
        fetch(
            SIDO_URL,
            {
                "serviceKey": CLEANEYE_KEY,
                "pageNo": 1,
                "numOfRows": 300,
                "type": "xml",
                "ac_year": 2017
            }
        )
    )

    regions = {
        row["SIDO_CD"]: row["SIDO_NAME"]
        for row in rows
        if row.get("SIDO_CD")
        and row.get("SIDO_NAME")
    }

    if not regions:
        raise RuntimeError(
            "No region codes returned"
        )

    print("Region codes:", len(regions))

    for code, name in regions.items():
        print(code, name)

    return regions


def collect_alio():
    jobs = {}
    page = 1
    expected = None

    while True:
        response = json.loads(
            fetch(
                ALIO_URL,
                {
                    "serviceKey": ALIO_KEY,
                    "resultType": "json",
                    "pageNo": page,
                    "numOfRows": 100,
                    "ongoingYn": "Y"
                }
            )
        )

        if str(response.get("resultCode")) != "200":
            raise RuntimeError("ALIO API error")

        if expected is None:
            expected = int(response["totalCount"])

        rows = response.get("result")

        if not isinstance(rows, list):
            raise RuntimeError(
                "Invalid ALIO response"
            )

        before = len(jobs)

        for row in rows:
            sn = row.get("recrutPblntSn")

            if sn is None:
                raise RuntimeError(
                    "ALIO job ID missing"
                )

            job_id = f"alio-{sn}"

            jobs[job_id] = {
                "id": job_id,
                "source": "잡알리오",
                "institution": text(
                    row.get("instNm")
                ),
                "title": text(
                    row.get("recrutPbancTtl")
                ),
                "region": text(
                    row.get("workRgnNmLst")
                ),
                "employment": text(
                    row.get("hireTypeNmLst")
                ),
                "category": text(
                    row.get("ncsCdNmLst")
                ),
                "headcount": text(
                    row.get("recrutNope")
                ),
                "start_date": normalize_date(
                    row.get("pbancBgngYmd")
                ),
                "end_date": normalize_date(
                    row.get("pbancEndYmd")
                ),
                "requirements": text(
                    row.get("aplyQlfcCn")
                ),
                "preferences": text(
                    row.get("prefCondCn")
                ),
                "selection": text(
                    row.get("scrnprcdrMthdExpln")
                ),
                "url": (
                    "https://job.alio.go.kr/"
                    f"recruitview.do?idx={sn}"
                ),
                "raw": row
            }

        print(
            f"ALIO page {page}: "
            f"{len(jobs)}/{expected}"
        )

        if len(jobs) >= expected:
            break

        if not rows or len(jobs) == before:
            raise RuntimeError(
                "ALIO pagination incomplete"
            )

        page += 1

        if page > 200:
            raise RuntimeError(
                "ALIO page limit reached"
            )

        time.sleep(0.3)

    return list(jobs.values())


def collect_cleaneye(regions):
    jobs = {}

    for code, region in regions.items():
        rows = xml_items(
            fetch(
                CLEANEYE_URL,
                {
                    "serviceKey": CLEANEYE_KEY,
                    "sidoCd": code,
                    "type": "xml"
                }
            )
        )

        print(
            f"CLEANEYE {region}: "
            f"{len(rows)} jobs"
        )

        for row in rows:
            sn = row.get("NO") or hashlib.sha256(
                json.dumps(
                    row,
                    ensure_ascii=False,
                    sort_keys=True
                ).encode()
            ).hexdigest()[:20]

            job_id = f"cleaneye-{sn}"

            jobs[job_id] = {
                "id": job_id,
                "source": "클린아이",
                "institution": text(
                    row.get("ENT_NAME")
                ),
                "title": text(
                    row.get("ENT_TITLE")
                ),
                "region": text(
                    row.get("SIDO_CD")
                ) or region,
                "employment": text(
                    row.get("JOB_TYPE")
                ),
                "category": text(
                    row.get("ENT_RECRUIT")
                ),
                "headcount": text(
                    row.get("EMPLOY_NUM")
                ),
                "status": text(
                    row.get("STATUS")
                ),
                "start_date": normalize_date(
                    row.get("PUB_DATE")
                ),
                "end_date": normalize_date(
                    row.get("PUB_END_DATE")
                ),
                "salary": text(
                    row.get("YEARINCOME")
                ),
                "requirements": text(
                    row.get("LOCAL_REASON")
                ),
                "preferences": text(
                    row.get("SPECIAL_ITEM")
                ),
                "selection": text(
                    row.get("JUDGE_METHOD")
                ),
                "duties": text(
                    row.get("DUTY_DETAIL")
                ),
                "url": text(row.get("URL")),
                "raw": row
            }

        time.sleep(0.3)

    return list(jobs.values())


def is_active(job):
    if job.get("status") in (
        "모집마감",
        "채용마감",
        "마감"
    ):
        return False

    end = job.get("end_date", "")
    start = job.get("start_date", "")

    if end and end < TODAY.isoformat():
        return False

    if start and start > TODAY.isoformat():
        return False

    return True

def is_upcoming(job):
    if job.get("status") in (
        "모집마감",
        "채용마감",
        "마감"
    ):
        return False

    start = job.get("start_date", "")
    end = job.get("end_date", "")

    return bool(
        start
        and start > TODAY.isoformat()
        and (not end or end >= start)
    )



def save_json(filename, data):
    path = DATA_DIR / filename
    temporary = path.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    temporary.replace(path)


def main():
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    history_file = DATA_DIR / "seen_ids.json"
    first_run = not history_file.exists()

    seen = set()

    if not first_run:
        seen = set(
            json.loads(
                history_file.read_text(
                    encoding="utf-8"
                )
            )
        )

    print("Collecting region codes...")
    regions = get_regions()

    print("Collecting ALIO...")
    alio = collect_alio()

    print("Collecting CLEANEYE...")
    cleaneye = collect_cleaneye(regions)

    jobs = alio + cleaneye

    for job in jobs:
        job["is_new"] = (
            not first_run
            and job["id"] not in seen
        )

    jobs.sort(
        key=lambda job: (
            job.get("start_date", ""),
            job["id"]
        ),
        reverse=True
    )

    active = [
        job for job in jobs
        if is_active(job)
    ]

    upcoming = [
        job for job in jobs
        if is_upcoming(job)
    ]

    new = [
        job for job in jobs
        if job["is_new"]
    ]

    status = {
        "updated_at": NOW.isoformat(),
        "success": True,
        "first_run": first_run,
        "alio_count": len(alio),
        "cleaneye_count": len(cleaneye),
        "region_count": len(regions),
        "regions": regions,
        "total_count": len(jobs),
        "active_count": len(active),
        "upcoming_count": len(upcoming),
        "new_count": len(new),
        "scope": (
            "ALIO ongoing notices and "
            "CLEANEYE regional API results"
        )
    }

    seen.update(
        job["id"] for job in jobs
    )

    save_json("all.json", jobs)
    save_json("active.json", active)
    save_json("upcoming.json", upcoming)
    save_json("new.json", new)
    save_json(
        "seen_ids.json",
        sorted(seen)
    )
    save_json("status.json", status)

    print(json.dumps(
        status,
        ensure_ascii=False,
        indent=2
    ))

    print("Collection completed!")


if __name__ == "__main__":
    main()
