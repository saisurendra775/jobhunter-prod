"""
JobHunter - Flask Backend
Deploy on: Render.com (free tier)
Cost: $0 — uses only free job board APIs, no paid keys
Scans every 5 minutes, logs to file + in-memory
"""

import re, json, logging, threading, hashlib, os
from datetime import datetime
from pathlib import Path

import requests
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from apscheduler.schedulers.background import BackgroundScheduler

# ── Setup ────────────────────────────────────────────────────────────────────
BASE     = Path(__file__).parent
LOGS     = BASE / "logs"
LOGS.mkdir(exist_ok=True)
LOG_FILE  = LOGS / "jobs.log"
DATA_FILE = LOGS / "found_jobs.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()]
)
log = logging.getLogger("jobhunter")

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "*"}})

# ── Profiles from resumes ────────────────────────────────────────────────────
DEFAULT_PROFILES = {
    "A": {
        "name": "Sai Surendra Munagala",
        "email": "saisurendra393@gmail.com",
        "role": "IT Support Engineer",
        "target_roles": [
            "IT Support Engineer", "Linux System Administrator",
            "Associate IT Support", "DevOps Engineer",
            "Cloud Support Engineer", "Systems Administrator",
            "Junior DevOps", "NOC Engineer", "Infrastructure Engineer",
        ],
        "skills": [
            "Linux", "Ubuntu", "Red Hat", "CentOS", "Bash Scripting",
            "Shell Scripting", "Docker", "Ansible", "AWS EC2",
            "Networking", "NFS", "FTP", "Samba", "Cockpit",
            "Nagios", "VMware", "LVM", "Troubleshooting", "RCA",
            "TCP/IP", "IoT",
        ],
        "experience": "7 months",
        "experience_type": "experienced",
        "education": "B.Tech EEE – Bharath Institute (CGPA 8.7, 2025)",
        "location": "Hyderabad",
        "salary_expectation": "3-6 LPA",
        "filename": "SaiSurendra_Resume.pdf",
    },
    "B": {
        "name": "Shaik Seema Kousar",
        "email": "seemakousar505@gmail.com",
        "role": "Data Analyst",
        "target_roles": [
            "Data Analyst", "Junior Data Analyst", "Business Analyst",
            "Power BI Developer", "BI Analyst", "SQL Analyst",
            "Data Reporting Analyst", "MIS Executive", "Analytics Engineer",
        ],
        "skills": [
            "Python", "Pandas", "NumPy", "SQL", "MySQL",
            "Power BI", "DAX", "Power Query", "Excel",
            "Data Cleaning", "EDA", "Dashboard Development",
            "Data Modeling", "Jupyter Notebook", "VS Code",
        ],
        "experience": "Fresher",
        "experience_type": "fresher",
        "education": "B.Tech CSE – CMR Institute of Technology (CGPA 8.12, 2025)",
        "location": "Hyderabad",
        "salary_expectation": "3-5 LPA",
        "filename": "seema_kousar_resume.pdf",
    },
}

state = {
    "profiles":   {k: dict(v) for k, v in DEFAULT_PROFILES.items()},
    "jobs":       {"A": [], "B": []},
    "seen_ids":   set(),
    "last_scan":  None,
    "scan_count": 0,
    "log_lines":  [],          # in-memory log for API
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}

MAX_LOG_LINES = 300


def add_log(msg: str):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{timestamp}  {msg}"
    state["log_lines"].append(line)
    if len(state["log_lines"]) > MAX_LOG_LINES:
        state["log_lines"] = state["log_lines"][-MAX_LOG_LINES:]
    log.info(msg)


# ── Scrapers (all free, no API keys) ─────────────────────────────────────────

def jid(title, company, link=""):
    return hashlib.md5(f"{title.lower()}{company.lower()}{link[:40]}".encode()).hexdigest()[:12]


def safe_get(url, params=None, timeout=12):
    try:
        r = requests.get(url, headers=HEADERS, params=params, timeout=timeout)
        r.raise_for_status()
        return r
    except Exception as e:
        add_log(f"[WARN] GET {url[:60]}: {e}")
        return None


def scrape_remotive(role, skills):
    jobs, q = [], role or (skills[0] if skills else "engineer")
    r = safe_get("https://remotive.com/api/remote-jobs", {"search": q, "limit": 8})
    if not r:
        return jobs
    for j in r.json().get("jobs", [])[:6]:
        jobs.append({
            "id":           jid(j.get("title",""), j.get("company_name",""), j.get("url","")),
            "title":        j.get("title",""),
            "company":      j.get("company_name",""),
            "location":     j.get("candidate_required_location","Remote"),
            "salary":       j.get("salary","") or "",
            "experience":   "",
            "requirements": j.get("tags",[])[:6],
            "description":  re.sub(r"<[^>]+>","",j.get("description",""))[:280],
            "apply_link":   j.get("url",""),
            "source":       "Remotive",
            "posted":       j.get("publication_date","")[:10],
        })
    return jobs


def scrape_arbeitnow(role):
    jobs = []
    r = safe_get("https://www.arbeitnow.com/api/job-board-api", {"search": role})
    if not r:
        return jobs
    for j in r.json().get("data",[])[:6]:
        jobs.append({
            "id":           jid(j.get("title",""), j.get("company_name",""), j.get("url","")),
            "title":        j.get("title",""),
            "company":      j.get("company_name",""),
            "location":     j.get("location",""),
            "salary":       "",
            "experience":   "",
            "requirements": j.get("tags",[])[:6],
            "description":  re.sub(r"<[^>]+>","",j.get("description",""))[:280],
            "apply_link":   j.get("url",""),
            "source":       "Arbeitnow",
            "posted":       j.get("created_at","")[:10],
        })
    return jobs


def scrape_findwork(role):
    jobs = []
    r = safe_get("https://findwork.dev/api/jobs/", {"search": role, "order_by": "-date"})
    if not r:
        return jobs
    try:
        for j in r.json().get("results",[])[:5]:
            jobs.append({
                "id":           jid(j.get("role",""), j.get("company_name",""), j.get("url","")),
                "title":        j.get("role",""),
                "company":      j.get("company_name",""),
                "location":     j.get("location","Remote"),
                "salary":       "",
                "experience":   "",
                "requirements": list(j.get("keywords",[])),
                "description":  j.get("text","")[:280],
                "apply_link":   j.get("url",""),
                "source":       "FindWork",
                "posted":       j.get("date_posted","")[:10],
            })
    except:
        pass
    return jobs


def build_links(role, location, skills, exp_type, salary):
    q        = requests.utils.quote(role)
    loc      = requests.utils.quote(location)
    slug     = role.lower().replace(" ","-").replace("/","-")
    loc_slug = location.lower()
    exp_code = "2" if exp_type == "fresher" else "3"
    exp_lbl  = "Fresher / Entry Level" if exp_type == "fresher" else "0–3 Years"
    jobs = []

    jobs.append({
        "id":           jid(role,"LinkedIn",location),
        "title":        f"{role} — LinkedIn (Last 24h)",
        "company":      "Multiple Companies",
        "location":     location,
        "salary":       salary,
        "experience":   exp_lbl,
        "requirements": skills[:6],
        "description":  f"Live LinkedIn search: {role} jobs in {location}, posted in last 24h, sorted newest.",
        "apply_link":   f"https://www.linkedin.com/jobs/search/?keywords={q}&location={loc}&f_E={exp_code}&f_TPR=r86400&sortBy=DD",
        "source":       "LinkedIn",
        "posted":       "Live",
    })
    exp_param = "0to1" if exp_type == "fresher" else "0to3"
    jobs.append({
        "id":           jid(role,"Naukri",location),
        "title":        f"{role} — Naukri.com",
        "company":      "Multiple Companies",
        "location":     location,
        "salary":       salary,
        "experience":   exp_lbl,
        "requirements": skills[:6],
        "description":  f"Naukri: {role} openings in {location}.",
        "apply_link":   f"https://www.naukri.com/{slug}-jobs-in-{loc_slug}?experience={exp_param}&sort=1",
        "source":       "Naukri",
        "posted":       "Live",
    })
    jobs.append({
        "id":           jid(role,"Indeed",location),
        "title":        f"{role} — Indeed India",
        "company":      "Multiple Companies",
        "location":     location,
        "salary":       salary,
        "experience":   exp_lbl,
        "requirements": skills[:6],
        "description":  f"Indeed India: Latest {role} jobs in {location}.",
        "apply_link":   f"https://in.indeed.com/jobs?q={q}&l={loc}&sort=date",
        "source":       "Indeed",
        "posted":       "Live",
    })
    if exp_type == "fresher":
        jobs.append({
            "id":           jid(role,"Internshala",location),
            "title":        f"{role} — Internshala",
            "company":      "Multiple Companies",
            "location":     location,
            "salary":       salary,
            "experience":   "Fresher",
            "requirements": skills[:6],
            "description":  f"Internshala: {role} fresher jobs in {location}.",
            "apply_link":   f"https://internshala.com/jobs/{slug}-jobs-in-{loc_slug}/",
            "source":       "Internshala",
            "posted":       "Live",
        })
    jobs.append({
        "id":           jid(role,"Glassdoor",location),
        "title":        f"{role} — Glassdoor",
        "company":      "Multiple Companies",
        "location":     location,
        "salary":       "Shows salary estimates",
        "experience":   exp_lbl,
        "requirements": skills[:6],
        "description":  f"Glassdoor: {role} jobs with salary + reviews.",
        "apply_link":   f"https://www.glassdoor.co.in/Job/jobs.htm?sc.keyword={q}&locKeyword={loc}&fromAge=1",
        "source":       "Glassdoor",
        "posted":       "Live",
    })
    jobs.append({
        "id":           jid(role,"TimesJobs",location),
        "title":        f"{role} — TimesJobs",
        "company":      "Multiple Companies",
        "location":     location,
        "salary":       salary,
        "experience":   exp_lbl,
        "requirements": skills[:6],
        "description":  f"TimesJobs: {role} listings in {location}.",
        "apply_link":   f"https://www.timesjobs.com/candidate/job-search.html?searchType=personalizedSearch&from=submit&txtKeywords={q}&txtLocation={loc}",
        "source":       "TimesJobs",
        "posted":       "Live",
    })
    return jobs


def scrape_all(profile):
    role, skills = profile["role"], profile["skills"]
    location, exp_type = profile["location"], profile["experience_type"]
    salary = profile.get("salary_expectation","")
    all_jobs = []
    for target in profile.get("target_roles",[role])[:3]:
        all_jobs += scrape_remotive(target, skills)
        all_jobs += scrape_arbeitnow(target)
        all_jobs += scrape_findwork(target)
    all_jobs += build_links(role, location, skills, exp_type, salary)
    seen, unique = set(), []
    for j in all_jobs:
        if j["id"] not in seen:
            seen.add(j["id"])
            unique.append(j)
    return unique


# ── Scan job ──────────────────────────────────────────────────────────────────

def run_scan():
    state["scan_count"] += 1
    state["last_scan"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    add_log(f"{'═'*55}")
    add_log(f"SCAN #{state['scan_count']}  |  {state['last_scan']}")
    add_log(f"{'═'*55}")
    for pid in ["A","B"]:
        p = state["profiles"][pid]
        if not p.get("role"):
            continue
        add_log(f"[{pid}] {p['name']} | {p['role']} | {p['experience']} | {p['location']}")
        jobs = scrape_all(p)
        new  = [j for j in jobs if j["id"] not in state["seen_ids"]]
        for j in new:
            state["seen_ids"].add(j["id"])
            add_log(f"[{pid}] ✦ NEW ▶ {j['title']} @ {j['company']} | "
                    f"Salary: {j['salary'] or 'N/A'} | Source: {j['source']} | {j['apply_link']}")
        state["jobs"][pid] = (new + state["jobs"][pid])[:60]
        add_log(f"[{pid}] Scan: {len(jobs)} found | {len(new)} new | {len(state['jobs'][pid])} stored")
    try:
        snapshot = {
            "last_scan": state["last_scan"],
            "scan_count": state["scan_count"],
            "profiles": {
                pid: {"name": state["profiles"][pid]["name"],
                      "role": state["profiles"][pid]["role"],
                      "jobs": state["jobs"][pid]}
                for pid in ["A","B"]
            }
        }
        DATA_FILE.write_text(json.dumps(snapshot, indent=2))
    except Exception as e:
        add_log(f"[ERROR] JSON save: {e}")
    add_log(f"{'═'*55}")


# ── Scheduler ─────────────────────────────────────────────────────────────────

scheduler = BackgroundScheduler(timezone="Asia/Kolkata")
scheduler.add_job(run_scan, "interval", minutes=5, id="scan")
scheduler.start()
threading.Timer(2.0, run_scan).start()


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def health():
    return jsonify({"status": "ok", "service": "JobHunter API", "scan_count": state["scan_count"]})


@app.route("/api/status")
def api_status():
    job = scheduler.get_job("scan")
    next_run = str(job.next_run_time)[:19] if job and job.next_run_time else "N/A"
    return jsonify({
        "last_scan":  state["last_scan"],
        "next_scan":  next_run,
        "scan_count": state["scan_count"],
        "profiles": {
            pid: {**state["profiles"][pid], "job_count": len(state["jobs"][pid])}
            for pid in ["A","B"]
        }
    })


@app.route("/api/jobs/<pid>")
def api_jobs(pid):
    pid = pid.upper()
    if pid not in ("A","B"):
        return jsonify({"error":"invalid profile"}), 400
    src  = request.args.get("source","")
    jobs = state["jobs"][pid]
    if src:
        jobs = [j for j in jobs if j.get("source","").lower() == src.lower()]
    return jsonify({"jobs": jobs, "count": len(jobs), "profile": state["profiles"][pid]})


@app.route("/api/update_profile", methods=["POST"])
def update_profile():
    data = request.get_json()
    pid  = data.get("profile","A").upper()
    if pid not in ("A","B"):
        return jsonify({"error":"invalid profile"}), 400
    p = state["profiles"][pid]
    for f in ["role","location","experience","experience_type","salary_expectation","name"]:
        if f in data:
            p[f] = data[f]
    if "skills" in data:
        p["skills"] = [s.strip() for s in data["skills"].split(",") if s.strip()]
    if "target_roles" in data:
        p["target_roles"] = [r.strip() for r in data["target_roles"].split(",") if r.strip()]
    add_log(f"[{pid}] Profile updated: role={p['role']} | loc={p['location']} | exp={p['experience_type']}")
    threading.Thread(target=run_scan, daemon=True).start()
    return jsonify({"success": True})


@app.route("/api/scan_now", methods=["POST"])
def scan_now():
    threading.Thread(target=run_scan, daemon=True).start()
    return jsonify({"success": True})


@app.route("/api/log")
def api_log():
    n = int(request.args.get("lines", 100))
    return jsonify({"lines": state["log_lines"][-n:]})


@app.route("/api/download_log")
def dl_log():
    try:
        return send_file(LOG_FILE, as_attachment=True, download_name="jobs.log")
    except:
        return jsonify({"error":"log not ready yet"}), 404


@app.route("/api/download_json")
def dl_json():
    try:
        return send_file(DATA_FILE, as_attachment=True, download_name="found_jobs.json")
    except:
        return jsonify({"error":"data not ready yet"}), 404


# Render.com keep-alive (pings itself)
@app.route("/ping")
def ping():
    return "pong", 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    add_log(f"🚀 JobHunter API → http://0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
