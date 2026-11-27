"""
Web form for nyc_jobs.py (Streamlit).

Local run:   pip install -r requirements.txt && streamlit run app.py
Free hosting: https://share.streamlit.io -> New app -> this repository -> app.py
"""
import io
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).parent
SCRIPT = ROOT / "nyc_jobs.py"
DAILY = ROOT / "docs" / "data"

T = {
    "ru": {
        "title": "Удалённые вакансии разработчиков в компаниях Нью-Йорка",
        "sub": "Web3 · AI · Healthcare. Вакансии с досок компаний, Hacker News и агрегаторов; события — с Luma.",
        "tab_daily": "Готовые данные (обновляются каждое утро)",
        "tab_search": "Новый поиск",
        "updated": "Обновлено",
        "no_daily": "Ежедневных данных пока нет. Запустите поиск во вкладке «Новый поиск».",
        "scope": "Откуда можно работать",
        "scope_opts": {
            "remote": "Любая страна + Европа + США (все удалённые)",
            "worldwide": "Только из любой страны",
            "europe": "Любая страна + Европа",
            "any": "Все вакансии, включая офисные",
        },
        "likely": "Включать компании, где Нью-Йорк не подтверждён (посты HN без доски вакансий)",
        "events": "Искать события в Нью-Йорке",
        "hn": "Hacker News «Who is hiring?»",
        "agg": "Агрегаторы (RemoteOK, Himalayas, Jobicy)",
        "age": "Не старше, дней (для HN и агрегаторов)",
        "ics": "Дополнительные iCal-ленты событий (по одной на строку, необязательно)",
        "sources": "Источники",
        "run": "Найти",
        "running": "Ищу вакансии… обычно 1–2 минуты",
        "done": "Готово",
        "failed": "Поиск завершился с ошибкой. Подробности в журнале ниже.",
        "jobs": "Вакансии",
        "evs": "События в Нью-Йорке",
        "dl_jobs": "Скачать вакансии (CSV)",
        "dl_events": "Скачать события (CSV)",
        "log": "Журнал запуска",
        "none_jobs": "Вакансий по этим условиям не найдено. Попробуйте расширить «Откуда можно работать» или включить неподтверждённые компании.",
        "none_events": "Подходящих событий не найдено.",
        "cols": {"company": "Компания", "title": "Вакансия", "remote_scope": "Откуда можно работать",
                 "niche": "Ниша", "nyc_hq": "Нью-Йорк", "posted": "Дата", "url": "Ссылка",
                 "date_ny": "Дата (Нью-Йорк)", "event": "Событие", "venue": "Место",
                 "hiring_companies": "Нанимающие компании"},
        "open": "открыть",
        "cached": "Показан результат такого же поиска, сделанного недавно (меньше часа назад).",
        "partial": "Часть источников не ответила ({n}). Результат может быть неполным — подробности в журнале.",
    },
    "en": {
        "title": "Remote developer jobs at New York companies",
        "sub": "Web3 · AI · Healthcare. Jobs from company job boards, Hacker News and aggregators; events from Luma.",
        "tab_daily": "Ready data (updated every morning)",
        "tab_search": "New search",
        "updated": "Updated",
        "no_daily": "No daily data yet. Run a search in the “New search” tab.",
        "scope": "Who can apply",
        "scope_opts": {
            "remote": "Anywhere + Europe + US (all remote)",
            "worldwide": "Anywhere only",
            "europe": "Anywhere + Europe",
            "any": "All jobs, including office",
        },
        "likely": "Include companies whose NYC office isn't confirmed (HN posts without a job board)",
        "events": "Find events in New York",
        "hn": "Hacker News “Who is hiring?”",
        "agg": "Aggregators (RemoteOK, Himalayas, Jobicy)",
        "age": "Max age, days (HN and aggregators)",
        "ics": "Extra iCal event feeds (one per line, optional)",
        "sources": "Sources",
        "run": "Search",
        "running": "Searching… usually 1–2 minutes",
        "done": "Done",
        "failed": "The search failed. See the log below.",
        "jobs": "Jobs",
        "evs": "New York events",
        "dl_jobs": "Download jobs (CSV)",
        "dl_events": "Download events (CSV)",
        "log": "Run log",
        "none_jobs": "No jobs match. Try a wider “Who can apply” or include unconfirmed companies.",
        "none_events": "No matching events.",
        "cols": {"company": "Company", "title": "Job", "remote_scope": "Who can apply",
                 "niche": "Niche", "nyc_hq": "NYC", "posted": "Date", "url": "Link",
                 "date_ny": "Date (New York)", "event": "Event", "venue": "Venue",
                 "hiring_companies": "Hiring companies"},
        "open": "open",
        "cached": "Showing the result of the same search run recently (less than an hour ago).",
        "partial": "Some sources did not respond ({n}). The result may be incomplete — see the log.",
    },
}

JOB_COLS = ["company", "title", "remote_scope", "niche", "nyc_hq", "posted", "url"]
EVENT_COLS = ["date_ny", "event", "venue", "hiring_companies", "niche", "url"]


def read_csv_text(text):
    if not text:
        return pd.DataFrame()
    return pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)


def show_tables(jobs_text, events_text, tr, key):
    jobs = read_csv_text(jobs_text)
    events = read_csv_text(events_text)
    link = st.column_config.LinkColumn(tr["cols"]["url"], display_text=tr["open"])

    st.subheader(f"{tr['jobs']} ({len(jobs)})")
    if len(jobs):
        cols = [c for c in JOB_COLS if c in jobs.columns]
        st.dataframe(jobs[cols].rename(columns={c: tr["cols"][c] for c in cols if c != "url"}),
                     column_config={"url": link}, hide_index=True, use_container_width=True)
        st.download_button(tr["dl_jobs"], jobs_text.encode("utf-8-sig"), "jobs.csv", "text/csv", key=f"dj-{key}")
    else:
        st.info(tr["none_jobs"])

    if events_text is not None:
        st.subheader(f"{tr['evs']} ({len(events)})")
        if len(events):
            cols = [c for c in EVENT_COLS if c in events.columns]
            st.dataframe(events[cols].rename(columns={c: tr["cols"][c] for c in cols if c != "url"}),
                         column_config={"url": link}, hide_index=True, use_container_width=True)
            st.download_button(tr["dl_events"], events_text.encode("utf-8-sig"), "events.csv", "text/csv",
                               key=f"de-{key}")
        else:
            st.info(tr["none_events"])


def build_args(p, out_dir):
    args = [sys.executable, str(SCRIPT), "--scope", p["scope"], "--max-age-days", str(p["age"]),
            "--out", str(out_dir / "jobs.csv"), "--events-out", str(out_dir / "events.csv")]
    if p["likely"]:
        args.append("--include-likely")
    if not p["hn"]:
        args.append("--no-hn")
    if not p["agg"]:
        args.append("--no-aggregators")
    if p["events"]:
        args.append("--events")
        for url in p["ics"]:
            args += ["--events-ics", url]
    return args


@st.cache_data(ttl=3600, show_spinner=False)
def run_search(params_json):
    """Runs nyc_jobs.py in its own process (searches from different users never mix).
    Cached for an hour per set of parameters."""
    p = json.loads(params_json)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        proc = subprocess.run(build_args(p, out), cwd=ROOT, capture_output=True, text=True, timeout=900)
        log = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
        jobs = (out / "jobs.csv").read_text(encoding="utf-8-sig") if (out / "jobs.csv").exists() else ""
        events = (out / "events.csv").read_text(encoding="utf-8-sig") if (out / "events.csv").exists() else None
    return {"ok": proc.returncode == 0, "log": log, "jobs": jobs, "events": events, "at": time.time()}


def main():
    st.set_page_config(page_title="NYC remote dev jobs", page_icon="🗽", layout="wide")
    lang = st.sidebar.radio("Language / Язык", ["ru", "en"], format_func=lambda x: "Русский" if x == "ru" else "English")
    tr = T[lang]
    st.title(tr["title"])
    st.caption(tr["sub"])

    tab_daily, tab_search = st.tabs([tr["tab_daily"], tr["tab_search"]])

    with tab_daily:
        jobs_file, events_file, meta_file = DAILY / "jobs.csv", DAILY / "events.csv", DAILY / "meta.json"
        if jobs_file.exists():
            try:
                meta = json.loads(meta_file.read_text())
                st.caption(f"{tr['updated']}: {meta.get('updated', '').replace('T', ' ').replace('Z', ' UTC')}")
            except Exception:
                pass
            show_tables(jobs_file.read_text(encoding="utf-8-sig"),
                        events_file.read_text(encoding="utf-8-sig") if events_file.exists() else None, tr, "daily")
        else:
            st.info(tr["no_daily"])

    with tab_search:
        with st.form("search"):
            scope = st.radio(tr["scope"], list(tr["scope_opts"]), format_func=lambda k: tr["scope_opts"][k])
            likely = st.checkbox(tr["likely"], value=True)
            events = st.checkbox(tr["events"], value=True)
            st.markdown(f"**{tr['sources']}**")
            c1, c2 = st.columns(2)
            hn = c1.checkbox(tr["hn"], value=True)
            agg = c2.checkbox(tr["agg"], value=True)
            age = st.slider(tr["age"], 7, 120, 45)
            ics = st.text_area(tr["ics"], height=80)
            submitted = st.form_submit_button(tr["run"], type="primary")

        if submitted:
            params = {"scope": scope, "likely": likely, "events": events, "hn": hn, "agg": agg, "age": age,
                      "ics": [u.strip() for u in ics.splitlines() if u.strip().startswith(("http", "webcal"))]}
            started = time.time()
            with st.spinner(tr["running"]):
                result = run_search(json.dumps(params, sort_keys=True))
            if result["at"] < started:
                st.caption(tr["cached"])
            failures = sum(1 for line in result["log"].splitlines()
                           if "error:" in line or "failed" in line or line.strip().startswith("! "))
            if result["ok"]:
                if failures:
                    st.warning(tr["partial"].format(n=failures))
                else:
                    st.success(tr["done"])
                show_tables(result["jobs"], result["events"], tr, "search")
            else:
                st.error(tr["failed"])
            with st.expander(tr["log"], expanded=not result["ok"]):
                st.code(result["log"] or "(empty)", language=None)


main()
