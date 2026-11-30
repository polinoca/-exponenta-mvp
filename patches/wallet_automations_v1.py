"""Business-configurable Wallet automations and daily executor."""
from pathlib import Path

main = Path("/app/app/main.py")
source = main.read_text(encoding="utf-8")
marker = "# EXPONENTA WALLET AUTOMATIONS V1"
if marker in source:
    print("Wallet automations already installed")
    raise SystemExit(0)

routes = r'''

# EXPONENTA WALLET AUTOMATIONS V1
import html as _wallet_html


def _wallet_automation_tables(db):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS loyalty_automation_rules (
          organization_id INTEGER PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
          birthday_enabled BOOLEAN NOT NULL DEFAULT FALSE,
          inactivity_enabled BOOLEAN NOT NULL DEFAULT FALSE,
          inactivity_days INTEGER NOT NULL DEFAULT 30,
          stamp_enabled BOOLEAN NOT NULL DEFAULT TRUE,
          reward_enabled BOOLEAN NOT NULL DEFAULT TRUE,
          proximity_enabled BOOLEAN NOT NULL DEFAULT FALSE,
          birthday_message VARCHAR(180) NOT NULL DEFAULT '¡Feliz cumpleaños! Tenemos un beneficio para ti.',
          inactivity_message VARCHAR(180) NOT NULL DEFAULT 'Te extrañamos. Vuelve a visitarnos y sigue acumulando beneficios.',
          updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS wallet_automation_log (
          id BIGSERIAL PRIMARY KEY,
          organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
          membership_id INTEGER NOT NULL REFERENCES loyalty_memberships(id) ON DELETE CASCADE,
          automation_kind VARCHAR(30) NOT NULL,
          delivery_date DATE NOT NULL DEFAULT CURRENT_DATE,
          created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          UNIQUE (organization_id, customer_id, membership_id, automation_kind, delivery_date)
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS organization_wallet_locations (
          id BIGSERIAL PRIMARY KEY,
          organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          name VARCHAR(120) NOT NULL,
          address VARCHAR(300),
          latitude DOUBLE PRECISION NOT NULL,
          longitude DOUBLE PRECISION NOT NULL,
          radius_m INTEGER NOT NULL DEFAULT 500,
          active BOOLEAN NOT NULL DEFAULT TRUE,
          created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    db.commit()


def _wallet_rule(db, organization_id):
    _wallet_automation_tables(db)
    row = db.execute(text("SELECT * FROM loyalty_automation_rules WHERE organization_id=:id"), {"id": organization_id}).mappings().first()
    if row:
        return row
    db.execute(text("INSERT INTO loyalty_automation_rules (organization_id) VALUES (:id) ON CONFLICT DO NOTHING"), {"id": organization_id})
    db.commit()
    return db.execute(text("SELECT * FROM loyalty_automation_rules WHERE organization_id=:id"), {"id": organization_id}).mappings().one()


_wallet_native_message_sender = send_google_wallet_message


def send_google_wallet_message(membership_id: int, header: str, body: str) -> bool:
    """Honor the business toggle even for immediate seal/reward events."""
    db = next(get_db())
    try:
        row = db.execute(text("""
          SELECT p.organization_id FROM loyalty_memberships m
          JOIN loyalty_programs p ON p.id=m.program_id WHERE m.id=:membership_id
        """), {"membership_id": membership_id}).mappings().first()
        if not row:
            return False
        rule = _wallet_rule(db, row["organization_id"])
        normalized = header.lower()
        allowed = (
            ("cumple" in normalized and rule["birthday_enabled"]) or
            ("algo para ti" in normalized and rule["inactivity_enabled"]) or
            ("recompensa" in normalized and rule["reward_enabled"]) or
            ("sello" in normalized and rule["stamp_enabled"])
        )
        return _wallet_native_message_sender(membership_id, header, body) if allowed else False
    finally:
        db.close()


def _sync_wallet_locations(db, organization_id):
    """Apply active business branches to the approved loyalty class for nearby alerts."""
    if not settings.google_wallet_ready:
        return False
    locations = db.execute(text("""
        SELECT latitude, longitude FROM organization_wallet_locations
        WHERE organization_id=:organization_id AND active=true ORDER BY id DESC LIMIT 10
    """), {"organization_id": organization_id}).mappings().all()
    class_id = getattr(settings, "google_wallet_loyalty_class_id", "") or f"{settings.google_wallet_issuer_id}.exponenta_club_v1"
    try:
        request = UrlRequest(
            "https://walletobjects.googleapis.com/walletobjects/v1/loyaltyClass/" + quote(class_id, safe="."),
            data=json.dumps({"merchantLocations": [{"latitude": float(x["latitude"]), "longitude": float(x["longitude"])} for x in locations]}).encode("utf-8"),
            headers={"Authorization": f"Bearer {_google_wallet_access_token()}", "Content-Type": "application/json"},
            method="PATCH",
        )
        with urlopen(request, timeout=12):
            pass
        return True
    except Exception:
        return False


@app.get("/negocio/automatizaciones", response_class=HTMLResponse)
def business_wallet_automations(request: Request, db: Session = Depends(get_db)):
    user, organization = business_admin_context(request, db)
    rule = _wallet_rule(db, organization.id)
    locations = db.execute(text("SELECT * FROM organization_wallet_locations WHERE organization_id=:id ORDER BY id DESC"), {"id": organization.id}).mappings().all()
    csrf = csrf_token_for(request)
    check = lambda key: "checked" if rule[key] else ""
    locations_html = "".join(
        f"<li><b>{_wallet_html.escape(row['name'])}</b> · {_wallet_html.escape(row['address'] or 'Sin dirección')}<br><small>{row['latitude']:.6f}, {row['longitude']:.6f} · radio {row['radius_m']} m</small></li>"
        for row in locations
    ) or "<li>Aún no hay sucursales configuradas.</li>"
    return HTMLResponse(f"""<!doctype html><html lang="es"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Automatizaciones · { _wallet_html.escape(organization.name) }</title>
    <style>body{{font-family:Inter,system-ui;background:#f7f4f1;color:#261b16;margin:0}}main{{max-width:760px;margin:34px auto;padding:0 18px}}a{{color:#744326}}.card{{background:#fff;border:1px solid #e4dbd3;border-radius:18px;padding:22px;margin:16px 0;box-shadow:0 8px 22px #3b21100a}}h1{{letter-spacing:-.04em}}label{{display:block;margin:12px 0;font-weight:650}}input[type=text],input[type=number]{{width:100%;box-sizing:border-box;padding:11px;border:1px solid #d8cdc4;border-radius:9px;margin-top:5px}}button{{background:#62351f;color:#fff;border:0;border-radius:10px;padding:12px 15px;font-weight:800;cursor:pointer}}small,p{{color:#6d625c;line-height:1.45}}ul{{padding-left:18px}}.grid{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}@media(max-width:600px){{.grid{{grid-template-columns:1fr}}}}</style>
    <main><a href="/negocio/lealtad">← Volver a lealtad</a><h1>Automatizaciones de Wallet</h1><p>Activa sólo los momentos que tengan sentido para tu negocio. Los mensajes se entregan dentro de Google Wallet cuando el cliente tiene una tarjeta activa.</p>
    <form class="card" method="post" action="/negocio/automatizaciones"><input type="hidden" name="csrf_token" value="{csrf}"><h2>Reglas de comunicación</h2>
    <label><input type="checkbox" name="birthday_enabled" {check('birthday_enabled')}> Cumpleaños</label><label>Mensaje de cumpleaños<input type="text" name="birthday_message" maxlength="180" value="{_wallet_html.escape(rule['birthday_message'])}"></label>
    <label><input type="checkbox" name="inactivity_enabled" {check('inactivity_enabled')}> Reactivar clientes sin visita</label><label>Días sin actividad<input type="number" name="inactivity_days" min="7" max="365" value="{rule['inactivity_days']}"></label><label>Mensaje de reactivación<input type="text" name="inactivity_message" maxlength="180" value="{_wallet_html.escape(rule['inactivity_message'])}"></label>
    <label><input type="checkbox" name="stamp_enabled" {check('stamp_enabled')}> Avisar cuando recibe sello/punto</label><label><input type="checkbox" name="reward_enabled" {check('reward_enabled')}> Avisar cuando libera beneficio</label><label><input type="checkbox" name="proximity_enabled" {check('proximity_enabled')}> Beneficios cercanos por sucursal</label><p><small>Google Wallet determina si muestra una alerta de cercanía. Se usan únicamente las sucursales activas de abajo.</small></p><button>Guardar automatizaciones</button></form>
    <form class="card" method="post" action="/negocio/automatizaciones/ubicaciones"><input type="hidden" name="csrf_token" value="{csrf}"><h2>Sucursales para cercanía</h2><div class="grid"><label>Nombre<input type="text" name="name" required maxlength="120" placeholder="Sucursal Centro"></label><label>Dirección<input type="text" name="address" maxlength="300"></label><label>Latitud<input type="number" step="any" name="latitude" required placeholder="20.673600"></label><label>Longitud<input type="number" step="any" name="longitude" required placeholder="-103.344000"></label></div><label>Radio de cercanía (metros)<input type="number" name="radius_m" min="100" max="5000" value="500"></label><button>Agregar sucursal</button><ul>{locations_html}</ul></form></main></html>""")


@app.post("/negocio/automatizaciones")
def save_business_wallet_automations(
    request: Request, csrf_token: str = Form(""), birthday_enabled: str = Form(""), inactivity_enabled: str = Form(""),
    stamp_enabled: str = Form(""), reward_enabled: str = Form(""), proximity_enabled: str = Form(""), inactivity_days: int = Form(30),
    birthday_message: str = Form(""), inactivity_message: str = Form(""), db: Session = Depends(get_db),
):
    _, organization = business_admin_context(request, db)
    verify_csrf(request, csrf_token)
    _wallet_automation_tables(db)
    db.execute(text("""
      INSERT INTO loyalty_automation_rules (organization_id,birthday_enabled,inactivity_enabled,inactivity_days,stamp_enabled,reward_enabled,proximity_enabled,birthday_message,inactivity_message,updated_at)
      VALUES (:id,:birthday,:inactive,:days,:stamp,:reward,:proximity,:birthday_message,:inactivity_message,NOW())
      ON CONFLICT (organization_id) DO UPDATE SET birthday_enabled=EXCLUDED.birthday_enabled,inactivity_enabled=EXCLUDED.inactivity_enabled,inactivity_days=EXCLUDED.inactivity_days,stamp_enabled=EXCLUDED.stamp_enabled,reward_enabled=EXCLUDED.reward_enabled,proximity_enabled=EXCLUDED.proximity_enabled,birthday_message=EXCLUDED.birthday_message,inactivity_message=EXCLUDED.inactivity_message,updated_at=NOW()
    """), {"id": organization.id, "birthday": bool(birthday_enabled), "inactive": bool(inactivity_enabled), "days": max(7, min(365, inactivity_days)), "stamp": bool(stamp_enabled), "reward": bool(reward_enabled), "proximity": bool(proximity_enabled), "birthday_message": birthday_message.strip()[:180] or "¡Feliz cumpleaños! Tenemos un beneficio para ti.", "inactivity_message": inactivity_message.strip()[:180] or "Te extrañamos. Vuelve a visitarnos y sigue acumulando beneficios."})
    db.commit()
    return RedirectResponse("/negocio/automatizaciones", status_code=303)


@app.post("/negocio/automatizaciones/ubicaciones")
def add_business_wallet_location(request: Request, csrf_token: str = Form(""), name: str = Form(""), address: str = Form(""), latitude: float = Form(0), longitude: float = Form(0), radius_m: int = Form(500), db: Session = Depends(get_db)):
    _, organization = business_admin_context(request, db)
    verify_csrf(request, csrf_token)
    if not name.strip() or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise HTTPException(422, "Revisa el nombre y las coordenadas de la sucursal.")
    _wallet_automation_tables(db)
    db.execute(text("INSERT INTO organization_wallet_locations (organization_id,name,address,latitude,longitude,radius_m) VALUES (:organization_id,:name,:address,:latitude,:longitude,:radius_m)"), {"organization_id": organization.id, "name": name.strip()[:120], "address": address.strip()[:300] or None, "latitude": latitude, "longitude": longitude, "radius_m": max(100, min(5000, radius_m))})
    db.commit()
    _sync_wallet_locations(db, organization.id)
    return RedirectResponse("/negocio/automatizaciones", status_code=303)


@app.post("/internal/wallet-automations/daily")
def run_wallet_automations_daily(request: Request, db: Session = Depends(get_db)):
    """Run from a Railway cron service. Idempotency is enforced per member/day/rule."""
    expected = __import__("os").environ.get("WALLET_AUTOMATION_SECRET", "")
    received = request.headers.get("X-Automation-Secret", "")
    if not expected or not secrets.compare_digest(expected, received):
        raise HTTPException(403, "Automatización no autorizada")
    _wallet_automation_tables(db)
    rules = db.execute(text("SELECT * FROM loyalty_automation_rules WHERE birthday_enabled=true OR inactivity_enabled=true")).mappings().all()
    sent = {"birthday": 0, "inactivity": 0}
    for rule in rules:
        candidates = db.execute(text("""
          SELECT m.id AS membership_id, c.id AS customer_id, c.name, c.birthday,
                 MAX(t.created_at) AS last_activity
          FROM loyalty_memberships m
          JOIN customers c ON c.id=m.customer_id
          LEFT JOIN loyalty_transactions t ON t.membership_id=m.id
          JOIN wallet_passes w ON w.membership_id=m.id AND w.provider='google' AND w.status='ready'
          WHERE m.active=true AND c.organization_id=:organization_id
          GROUP BY m.id,c.id,c.name,c.birthday
        """), {"organization_id": rule["organization_id"]}).mappings().all()
        for member in candidates:
            kind = None
            title = None
            body = None
            if rule["birthday_enabled"] and member["birthday"] and member["birthday"].month == datetime.now().month and member["birthday"].day == datetime.now().day:
                kind, title, body = "birthday", "¡Feliz cumpleaños!", rule["birthday_message"]
            elif rule["inactivity_enabled"] and (member["last_activity"] is None or (datetime.now(timezone.utc) - member["last_activity"]).days >= rule["inactivity_days"]):
                kind, title, body = "inactivity", "Tenemos algo para ti", rule["inactivity_message"]
            if not kind:
                continue
            inserted = db.execute(text("""
              INSERT INTO wallet_automation_log (organization_id,customer_id,membership_id,automation_kind)
              VALUES (:organization_id,:customer_id,:membership_id,:kind)
              ON CONFLICT (organization_id,customer_id,membership_id,automation_kind,delivery_date) DO NOTHING
              RETURNING id
            """), {"organization_id": rule["organization_id"], "customer_id": member["customer_id"], "membership_id": member["membership_id"], "kind": kind}).scalar()
            if inserted and send_google_wallet_message(member["membership_id"], title, body):
                sent[kind] += 1
        db.commit()
    return {"ok": True, "sent": sent}
'''

main.write_text(source + routes + "\n", encoding="utf-8")
print("Wallet automations V1 installed")
