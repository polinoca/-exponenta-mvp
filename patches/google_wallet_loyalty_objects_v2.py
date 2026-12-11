"""Use the approved Google Wallet Loyalty class for every Exponenta pass.

The early launch implementation created Generic passes.  The issuer already owns an
approved Loyalty class, so this final compatibility patch replaces the save and live
sync payloads with Loyalty Object payloads.  It intentionally leaves the database
contract unchanged: every membership still has one opaque external object id.
"""
# Production deployment marker: this patch must be applied after Wallet public routes.
from pathlib import Path


def replace_between(source: str, start: str, end: str, replacement: str) -> str:
    import ast
    tree = ast.parse(source)
    name = start.removeprefix("def ").split("(")[0]
    node = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if node is None:
        raise SystemExit(f"missing function: {name}")
    lines = source.splitlines(keepends=True)
    return "".join(lines[:node.lineno - 1]) + replacement + "".join(lines[node.end_lineno:])



config = Path("/app/app/config.py")
config_text = config.read_text(encoding="utf-8")
issuer_field = '    google_wallet_issuer_id: str = os.getenv("GOOGLE_WALLET_ISSUER_ID", "").strip()\n'
class_field = issuer_field + '    google_wallet_loyalty_class_id: str = os.getenv("GOOGLE_WALLET_LOYALTY_CLASS_ID", "").strip()\n'
if "google_wallet_loyalty_class_id" not in config_text:
    if issuer_field not in config_text:
        raise SystemExit("Google Wallet issuer field missing")
    config_text = config_text.replace(issuer_field, class_field, 1)
    config.write_text(config_text, encoding="utf-8")

main = Path("/app/app/main.py")
text = main.read_text(encoding="utf-8")

# V1 deliberately gated issuance behind a test flag.  This is the production
# integration layer, so a configured and approved issuer may issue real passes.
text = text.replace(
    'if provider == "google" and settings.google_wallet_ready and settings.google_wallet_test_enabled:',
    'if provider == "google" and settings.google_wallet_ready:',
    1,
)
text = text.replace(
    '"mode": "test" if (settings.google_wallet_ready and settings.google_wallet_test_enabled) else "mock",',
    '"mode": "real" if settings.google_wallet_ready else "mock",',
    1,
)

helper = r'''def google_wallet_save_url(
    *,
    membership: LoyaltyMembership,
    customer: Customer,
    program: LoyaltyProgram,
    organization: Organization,
    wallet_branding=None,
) -> tuple[str, str]:
    """Create a signed Save to Google Wallet link for the approved loyalty class."""
    if not settings.google_wallet_ready:
        raise ValueError("Google Wallet no está configurado")
    try:
        credentials = json.loads(settings.google_wallet_service_account_json)
        client_email = credentials["client_email"]
        private_key = credentials["private_key"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("Credenciales de Google Wallet inválidas") from exc

    issuer = settings.google_wallet_issuer_id
    class_id = getattr(settings, "google_wallet_loyalty_class_id", "") or f"{issuer}.exponenta_club_v1"
    token_suffix = _wallet_suffix(membership.wallet_token[:40], f"member{membership.id}")
    object_id = f"{issuer}.member_{membership.id}_{token_suffix}"
    member_url = f"{settings.app_base_url.rstrip('/')}/m/{membership.wallet_token}"
    scan_url = f"{settings.app_base_url.rstrip('/')}/s/{membership.wallet_token}"
    payload = {
        "id": object_id,
        "classId": class_id,
        "state": "ACTIVE",
        "accountId": f"EX-{membership.id}",
        "accountName": customer.name[:80],
        "loyaltyPoints": {
            "label": "Sellos" if getattr(program.mechanic, "value", program.mechanic) == "visits" else "Puntos",
            "balance": {"int": membership.stamps},
        },
        "barcode": {"type": "QR_CODE", "value": scan_url},
        "textModulesData": [
            {"id": "progress", "header": "PROGRESO", "body": f"{membership.stamps} / {program.stamps_required} sellos"},
            {"id": "reward", "header": "RECOMPENSA", "body": program.reward_name},
        ],
        "linksModuleData": {"uris": [{"uri": member_url, "description": "Abrir mi tarjeta Exponenta", "id": "member_card"}]},
    }
    claims = {
        "iss": client_email, "aud": "google", "typ": "savetowallet", "iat": int(time.time()),
        "origins": [settings.app_base_url], "payload": {"loyaltyObjects": [payload]},
    }
    signed = jwt.encode(claims, private_key, algorithm="RS256")
    return f"https://pay.google.com/gp/v/save/{signed}", object_id


'''
text = replace_between(text, "def google_wallet_save_url(", "@app.get(\"/m/{token}/wallet/{provider}\")", helper)

live_payload = r'''def _google_wallet_live_payload(membership, customer, program, organization, wallet_branding) -> dict:
    app_url = settings.app_base_url.rstrip("/")
    scan_url = f"{app_url}/s/{membership.wallet_token}"
    member_url = f"{app_url}/m/{membership.wallet_token}"
    label = "Sellos" if getattr(program.mechanic, "value", program.mechanic) == "visits" else "Puntos"
    return {
        "state": "ACTIVE",
        "accountId": f"EX-{membership.id}",
        "accountName": customer.name[:80],
        "loyaltyPoints": {"label": label, "balance": {"int": membership.stamps}},
        "barcode": {"type": "QR_CODE", "value": scan_url},
        "textModulesData": [
            {"id": "progress", "header": "PROGRESO", "body": f"{membership.stamps} / {program.stamps_required} sellos"},
            {"id": "reward", "header": "RECOMPENSA", "body": program.reward_name},
        ],
        "linksModuleData": {"uris": [{"uri": member_url, "description": "Abrir mi tarjeta Exponenta", "id": "member_card"}]},
        # Google decides delivery; this requests an update notification only when eligible.
        "notifyPreference": "NOTIFY_ON_UPDATE",
    }


'''
text = replace_between(text, "def _google_wallet_live_payload(", "def sync_google_wallet_membership(", live_payload)
text = text.replace(
    'GOOGLE_WALLET_OBJECT_URL = "https://walletobjects.googleapis.com/walletobjects/v1/genericObject/"',
    'GOOGLE_WALLET_OBJECT_URL = "https://walletobjects.googleapis.com/walletobjects/v1/loyaltyObject/"',
    1,
)

message_helper = r'''
def send_google_wallet_message(membership_id: int, header: str, body: str) -> bool:
    """Append a Wallet message and request its native notification, when Google permits it."""
    if not settings.google_wallet_ready:
        return False
    db = next(get_db())
    try:
        wallet_pass = db.scalar(select(WalletPass).where(
            WalletPass.membership_id == membership_id,
            WalletPass.provider == "google",
            WalletPass.status == "ready",
        ))
        if not wallet_pass or not wallet_pass.external_id:
            return False
        request = UrlRequest(
            GOOGLE_WALLET_OBJECT_URL + quote(wallet_pass.external_id, safe=".") + "/addMessage",
            data=json.dumps({"message": {
                "header": header[:60], "body": body[:120], "messageType": "TEXT_AND_NOTIFY",
            }}).encode("utf-8"),
            headers={"Authorization": f"Bearer {_google_wallet_access_token()}", "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=12):
            pass
        return True
    except Exception:
        return False
    finally:
        db.close()


'''
needle = "@event.listens_for(Session, \"after_flush\")"
if "def send_google_wallet_message(" not in text:
    if needle not in text:
        raise SystemExit("live sync insertion marker missing")
    text = text.replace(needle, message_helper + needle, 1)

# One message per immediate business event; Google enforces its own delivery cap.
stamp_needle = "    reached_reward = membership.stamps >= program.stamps_required\n"
stamp_insert = stamp_needle + '''    send_google_wallet_message(
        membership.id,
        "Recompensa disponible" if reached_reward else "Sello acreditado",
        (f"Ya puedes usar: {program.reward_name}" if reached_reward else f"Llevas {membership.stamps} de {program.stamps_required} sellos."),
    )
'''
if stamp_needle not in text:
    raise SystemExit("stamp notification insertion marker missing")
text = text.replace(stamp_needle, stamp_insert, 1)

# Some historical source snapshots omit the Railway health endpoints.  The
# endpoint is deliberately tiny and bypasses the HTTPS redirect via production_patch.
if '@app.get("/health")' not in text:
    text += '''\n\n@app.get("/health")\ndef wallet_health_check():\n    return {"status": "ok", "service": "exponenta"}\n'''

main.write_text(text, encoding="utf-8")
print("Google Wallet Loyalty Objects V2 applied")
