"""
"נהג זמין" - גרסה 2
=====================
שרת Flask אחד שמגיש את אתר הנוסעים (ציבורי, פורט 80) ומספק API
לאפליקציית הנהג לאנדרואיד (ראו תיקיית DriverApp/).

ה-API של הנהג מאובטח בטוקן (לא עוגיית סשן) כדי שאפליקציית האנדרואיד
תוכל להתחבר אליו בקלות:

  POST /api/driver/login            {pin}                 -> {token}
  POST /api/driver/toggle           Bearer token  {available, note}
  POST /api/driver/location         Bearer token  {lat, lng}
  GET  /api/driver/requests         Bearer token
  POST /api/driver/requests/<id>/<approve|decline>   Bearer token

API ציבורי לנוסעים:
  GET  /api/status            -> {available, note, lat, lng}   (lat/lng = מיקום הנהג, רק אם פנוי)
  POST /api/request           {name, note, lat, lng}  -> {id}
  GET  /api/request/<id>      -> {status, name}

הרצה:
    pip install flask --break-system-packages
    sudo python3 app.py        # פורט 80 דורש הרשאות root בלינוקס
"""

import json
import os
import time
import uuid
from flask import Flask, request, jsonify, render_template_string

PORT = 80
DRIVER_PIN = "1234"           # <-- שנו קוד אישי כאן
DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "db.json")
REQUEST_TTL_SECONDS = 60 * 60 * 6
LOCATION_STALE_SECONDS = 60 * 2   # מיקום נהג ישן מ-2 דק' לא מוצג

app = Flask(__name__)

_data = {
    "available": False,
    "note": "",
    "driver_lat": None,
    "driver_lng": None,
    "driver_loc_updated_at": 0,
    "requests": [],
}
_tokens = set()


def load_db():
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                _data.update(json.load(f))
        except Exception:
            pass


def save_db():
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(_data, f, ensure_ascii=False, indent=2)


def cleanup_requests():
    now = time.time()
    _data["requests"] = [r for r in _data["requests"] if now - r["created_at"] < REQUEST_TTL_SECONDS]


def auth_ok():
    h = request.headers.get("Authorization", "")
    token = h.replace("Bearer ", "").strip()
    return token in _tokens


load_db()

# ---------------------------------------------------------------------------
# API ציבורי (נוסעים)
# ---------------------------------------------------------------------------
@app.get("/api/status")
def api_status():
    lat = lng = None
    if _data["available"] and time.time() - _data["driver_loc_updated_at"] < LOCATION_STALE_SECONDS:
        lat, lng = _data["driver_lat"], _data["driver_lng"]
    return jsonify({"available": _data["available"], "note": _data["note"], "lat": lat, "lng": lng})


@app.post("/api/request")
def api_create_request():
    if not _data["available"]:
        return jsonify({"error": "הנהג לא פנוי כרגע"}), 400
    body = request.get_json(force=True, silent=True) or {}
    name = (body.get("name") or "").strip()[:60]
    if not name:
        return jsonify({"error": "חובה להזין שם"}), 400
    rid = uuid.uuid4().hex[:8]
    item = {
        "id": rid,
        "name": name,
        "note": (body.get("note") or "").strip()[:200],
        "lat": body.get("lat"),
        "lng": body.get("lng"),
        "status": "pending",
        "created_at": time.time(),
    }
    cleanup_requests()
    _data["requests"].append(item)
    save_db()
    return jsonify({"id": rid})


@app.get("/api/request/<rid>")
def api_request_status(rid):
    for r in _data["requests"]:
        if r["id"] == rid:
            return jsonify({"status": r["status"], "name": r["name"]})
    return jsonify({"error": "not found"}), 404


# ---------------------------------------------------------------------------
# API של הנהג (אפליקציית אנדרואיד)
# ---------------------------------------------------------------------------
@app.post("/api/driver/login")
def api_driver_login():
    body = request.get_json(force=True, silent=True) or {}
    if body.get("pin") == DRIVER_PIN:
        token = uuid.uuid4().hex
        _tokens.add(token)
        return jsonify({"token": token})
    return jsonify({"error": "קוד שגוי"}), 401


@app.post("/api/driver/toggle")
def api_driver_toggle():
    if not auth_ok():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(force=True, silent=True) or {}
    _data["available"] = bool(body.get("available"))
    _data["note"] = (body.get("note") or "").strip()[:200]
    if not _data["available"]:
        _data["driver_lat"] = _data["driver_lng"] = None
    save_db()
    return jsonify({"ok": True})


@app.post("/api/driver/location")
def api_driver_location():
    if not auth_ok():
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(force=True, silent=True) or {}
    lat, lng = body.get("lat"), body.get("lng")
    if lat is None or lng is None:
        return jsonify({"error": "missing lat/lng"}), 400
    _data["driver_lat"], _data["driver_lng"] = lat, lng
    _data["driver_loc_updated_at"] = time.time()
    save_db()
    return jsonify({"ok": True})


@app.get("/api/driver/requests")
def api_driver_requests():
    if not auth_ok():
        return jsonify({"error": "unauthorized"}), 401
    cleanup_requests()
    reqs = sorted(_data["requests"], key=lambda r: r["created_at"], reverse=True)
    return jsonify({"available": _data["available"], "note": _data["note"], "requests": reqs})


@app.post("/api/driver/requests/<rid>/<action>")
def api_driver_decide(rid, action):
    if not auth_ok():
        return jsonify({"error": "unauthorized"}), 401
    if action not in ("approve", "decline"):
        return jsonify({"error": "bad action"}), 400
    for r in _data["requests"]:
        if r["id"] == rid:
            r["status"] = "approved" if action == "approve" else "declined"
            save_db()
            return jsonify({"ok": True})
    return jsonify({"error": "not found"}), 404


# ---------------------------------------------------------------------------
# אתר הנוסעים - עיצוב בסגנון אובר
# ---------------------------------------------------------------------------
RIDER_HTML = """
<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>בקשת נסיעה</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css">
<style>
:root{--black:#000;--white:#fff;--gray-900:#1a1a1a;--gray-700:#4a4a4a;--gray-500:#757575;
--gray-200:#e8e8e8;--gray-100:#f6f6f6;--green:#05a357;--red:#e11900;}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;background:var(--black)}
#map{position:fixed;inset:0;z-index:0}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:10;background:var(--white);
border-radius:20px 20px 0 0;box-shadow:0 -8px 30px rgba(0,0,0,.25);
padding:18px 20px calc(20px + env(safe-area-inset-bottom,0px));
transition:transform .25s ease;}
.sheet-handle{width:36px;height:4px;background:var(--gray-200);border-radius:3px;margin:0 auto 14px}
.top-pill{position:fixed;top:calc(16px + env(safe-area-inset-top,0px));left:50%;transform:translateX(-50%);
z-index:10;background:var(--white);border-radius:30px;padding:9px 18px;font-weight:700;font-size:.92rem;
box-shadow:0 4px 14px rgba(0,0,0,.18);display:flex;align-items:center;gap:8px}
.dot{width:9px;height:9px;border-radius:50%}
.dot.ok{background:var(--green)}
.dot.no{background:var(--gray-500)}
h2{font-size:1.3rem;margin:0 0 4px;font-weight:800}
.sub{color:var(--gray-500);font-size:.9rem;margin-bottom:14px}
.field{width:100%;padding:16px;border-radius:12px;border:1px solid var(--gray-200);
background:var(--gray-100);font-size:1rem;margin-bottom:10px;color:var(--black)}
.field:focus{outline:none;border-color:var(--black)}
.cta{width:100%;padding:17px;border:none;border-radius:12px;font-size:1.05rem;font-weight:800;
cursor:pointer;background:var(--black);color:var(--white)}
.cta:disabled{background:var(--gray-200);color:var(--gray-500)}
.cta.secondary{background:var(--gray-100);color:var(--black);margin-top:8px}
.msg{text-align:center;color:var(--red);font-size:.85rem;margin-top:8px;min-height:1.1em}
.spinner{width:22px;height:22px;border:3px solid var(--gray-200);border-top-color:var(--black);
border-radius:50%;animation:spin 0.8s linear infinite;margin:0 auto 12px}
@keyframes spin{to{transform:rotate(360deg)}}
.center{text-align:center}
.status-row{display:flex;align-items:center;gap:10px;margin-bottom:4px}
.status-row .big{font-size:1.1rem;font-weight:800}
</style></head><body>
<div id="map"></div>
<div class="top-pill" id="topPill"><span class="dot no" id="topDot"></span><span id="topText">בודק זמינות…</span></div>

<div class="sheet" id="sheet">
  <div class="sheet-handle"></div>
  <div id="sheetBody"></div>
</div>

<script src="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
let map = L.map('map', {zoomControl:false, attributionControl:false}).setView([32.08, 34.78], 13);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom:19}).addTo(map);

const carIcon = L.divIcon({html:'🚗', className:'', iconSize:[30,30]});
const pinIcon = L.divIcon({html:'📍', className:'', iconSize:[26,26]});
let driverMarker = null, myMarker = null, myLat = null, myLng = null, haveCentered = false;

navigator.geolocation && navigator.geolocation.watchPosition((pos)=>{
  myLat = pos.coords.latitude; myLng = pos.coords.longitude;
  if(!myMarker){ myMarker = L.marker([myLat,myLng], {icon:pinIcon}).addTo(map); }
  else { myMarker.setLatLng([myLat,myLng]); }
  if(!haveCentered){ map.setView([myLat,myLng], 15); haveCentered = true; }
}, ()=>{}, {enableHighAccuracy:true});

function sheet(html){ document.getElementById('sheetBody').innerHTML = html; }

function renderIdle(available, note){
  if(!available){
    sheet('<h2>אין נהג זמין כרגע</h2><div class="sub">נסו שוב בעוד כמה דקות</div><button class="cta" disabled>אין נהג פנוי</button>');
    return;
  }
  sheet(`
    <h2>לאן תרצו לנסוע?</h2>
    <div class="sub">${note ? note : 'הנהג פנוי עכשיו'}</div>
    <input class="field" id="name" placeholder="השם שלך">
    <input class="field" id="note" placeholder="הערה למיקום האיסוף (אופציונלי)">
    <button class="cta" id="reqBtn">בקש נסיעה</button>
    <div class="msg" id="msg"></div>
  `);
  document.getElementById('reqBtn').onclick = sendRequest;
}

function renderWaiting(){
  sheet(`<div class="center"><div class="spinner"></div><div class="status-row" style="justify-content:center">
  <span class="big">מחפש אישור מהנהג…</span></div><div class="sub">זה ייקח כמה שניות</div></div>`);
}

function renderApproved(){
  sheet(`<div class="status-row"><span class="dot ok"></span><span class="big">הנהג אישר! בדרך אליך</span></div>
  <div class="sub">עקבו אחרי המיקום שלו על המפה</div>
  <button class="cta secondary" onclick="resetFlow()">בקשה חדשה</button>`);
}

function renderDeclined(){
  sheet(`<div class="status-row"><span class="dot no"></span><span class="big">הבקשה נדחתה</span></div>
  <button class="cta" onclick="resetFlow()">נסה שוב</button>`);
}

function resetFlow(){ localStorage.removeItem('reqId'); refreshStatus(); }

async function sendRequest(){
  const name = document.getElementById('name').value.trim();
  if(!name){ document.getElementById('msg').textContent = 'יש להזין שם'; return; }
  const note = document.getElementById('note').value.trim();
  const body = {name, note, lat: myLat, lng: myLng};
  const r = await fetch('/api/request', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const d = await r.json();
  if(d.error){ document.getElementById('msg').textContent = d.error; return; }
  localStorage.setItem('reqId', d.id);
  renderWaiting();
  pollMyRequest(d.id);
}

async function pollMyRequest(id){
  const r = await fetch('/api/request/'+id);
  if(r.status !== 200){ return; }
  const d = await r.json();
  if(d.status === 'approved'){ renderApproved(); return; }
  if(d.status === 'declined'){ renderDeclined(); return; }
  setTimeout(()=>pollMyRequest(id), 2500);
}

async function refreshStatus(){
  const r = await fetch('/api/status'); const d = await r.json();
  document.getElementById('topDot').className = 'dot ' + (d.available ? 'ok' : 'no');
  document.getElementById('topText').textContent = d.available ? 'יש נהג פנוי' : 'אין נהג זמין';

  if(d.available && d.lat && d.lng){
    if(!driverMarker){ driverMarker = L.marker([d.lat,d.lng], {icon:carIcon}).addTo(map); }
    else { driverMarker.setLatLng([d.lat,d.lng]); }
  } else if(driverMarker){
    map.removeLayer(driverMarker); driverMarker = null;
  }

  const existing = localStorage.getItem('reqId');
  if(!existing){
    renderIdle(d.available, d.note);
  }
}

refreshStatus();
setInterval(refreshStatus, 4000);
const existing = localStorage.getItem('reqId');
if(existing){ renderWaiting(); pollMyRequest(existing); }
</script>
</body></html>
"""


@app.get("/")
def rider_page():
    return render_template_string(RIDER_HTML)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=False)
