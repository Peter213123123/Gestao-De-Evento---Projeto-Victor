import base64
import json
import os
import socket

import firebase_admin
from firebase_admin import credentials, firestore

from core.config import settings

DEFAULT_PROJECT_ID = "gestaodeeventosacademicos"


def _porta_local_ativa(host: str, port: int) -> bool:
    """Verifica rapidamente se um emulador local está escutando na porta."""
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def _configurar_emuladores_locais() -> bool:
    """Ativa os emuladores locais do Firebase apenas fora de produção."""
    em_producao = bool(
        os.getenv("RENDER")
        or os.getenv("K_SERVICE")
        or os.getenv("ENVIRONMENT", "").strip().lower() == "production"
    )
    if em_producao:
        return False

    ativo = bool(os.getenv("FIRESTORE_EMULATOR_HOST") or os.getenv("FIREBASE_AUTH_EMULATOR_HOST"))

    if not os.getenv("FIRESTORE_EMULATOR_HOST") and _porta_local_ativa("127.0.0.1", 8080):
        os.environ["FIRESTORE_EMULATOR_HOST"] = "127.0.0.1:8080"
        ativo = True

    if not os.getenv("FIREBASE_AUTH_EMULATOR_HOST") and _porta_local_ativa("127.0.0.1", 9099):
        os.environ["FIREBASE_AUTH_EMULATOR_HOST"] = "127.0.0.1:9099"
        ativo = True

    return ativo


def _load_firebase_credentials() -> tuple[credentials.Certificate | None, str]:
    """Carrega as credenciais do Firebase via variável de ambiente ou arquivo local."""
    cred_json = os.getenv("FIREBASE_CREDENTIALS_JSON", "").strip()
    cred_b64 = os.getenv("FIREBASE_CREDENTIALS_BASE64", "").strip()

    if cred_b64 and not cred_json:
        cred_json = base64.b64decode(cred_b64).decode("utf-8")

    if cred_json:
        try:
            cred_dict = json.loads(cred_json)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "FIREBASE_CREDENTIALS_JSON inválido: verifique se o JSON está completo."
            ) from exc
        if isinstance(cred_dict.get("private_key"), str):
            cred_dict["private_key"] = cred_dict["private_key"].replace("\\n", "\n")
        return credentials.Certificate(cred_dict), cred_dict.get("project_id", DEFAULT_PROJECT_ID)

    if settings.FIREBASE_CREDENTIALS_PATH and os.path.exists(settings.FIREBASE_CREDENTIALS_PATH):
        with open(settings.FIREBASE_CREDENTIALS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("type") == "service_account" and data.get("private_key"):
            return credentials.Certificate(settings.FIREBASE_CREDENTIALS_PATH), data.get(
                "project_id", DEFAULT_PROJECT_ID
            )

    return None, os.getenv("FIREBASE_PROJECT_ID", DEFAULT_PROJECT_ID)


_usando_emulador = _configurar_emuladores_locais()
_cred, _project_id = _load_firebase_credentials()

# Garante que o Firebase não seja inicializado duas vezes
if not firebase_admin._apps:
    if _cred is not None:
        firebase_admin.initialize_app(_cred, options={"projectId": _project_id})
    elif _usando_emulador:
        firebase_admin.initialize_app(options={"projectId": _project_id})
    else:
        raise RuntimeError(
            "Credenciais do Firebase não configuradas. "
            "Defina FIREBASE_CREDENTIALS_JSON, FIREBASE_CREDENTIALS_BASE64 ou FIREBASE_CREDENTIALS_PATH."
        )

# Exporta o db para ser usado nas rotas
db = firestore.client()
