import os
import uuid
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from firebase_admin import auth as fb_auth
import jwt
from schemas.usuario_schema import (
    EsqueciSenhaRequest,
    RedefinirSenhaRequest,
    UsuarioCriar,
    UsuarioPerfilUpdate,
    UsuarioResponse,
)
from core.database import db
from core.email_service import enviar_email_recuperacao_senha
from core.security import (
    create_access_token,
    create_password_reset_token,
    get_password_hash,
    verify_password,
    verify_password_reset_token,
)
from core.auth import get_current_user
from core.permissoes import ADMIN, PARTICIPANTE, permissao

router = APIRouter()


def _sincronizar_usuario_auth_emulator(uid: str, email: str, senha: str, nome: str | None = None) -> None:
    """Espelha criação/atualização no Auth Emulator quando FIREBASE_AUTH_EMULATOR_HOST estiver ativo."""
    if not os.getenv("FIREBASE_AUTH_EMULATOR_HOST"):
        return
    try:
        try:
            user_record = fb_auth.get_user_by_email(email)
            fb_auth.update_user(user_record.uid, password=senha, display_name=nome or user_record.display_name)
        except fb_auth.UserNotFoundError:
            fb_auth.create_user(uid=uid, email=email, password=senha, display_name=nome or "")
    except Exception:
        # Não interrompe o fluxo principal caso o emulador recuse ou já exista
        pass


@router.post(
    "/",
    response_model=UsuarioResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Cadastrar usuário",
    description="Cadastro público de usuário. Sempre cria o perfil 'participante' e armazena a senha com hash bcrypt.",
    responses={
        400: {"description": "E-mail já cadastrado no sistema"},
        422: {"description": "Dados de entrada inválidos"},
    },
)
def criar_usuario(usuario: UsuarioCriar):
    email_normalizado = usuario.email.strip().lower()
    existente = db.collection("usuarios").where("email", "==", email_normalizado).limit(1).get()
    if existente:
        raise HTTPException(status_code=400, detail="E-mail já cadastrado no sistema")

    senha_criptografada = get_password_hash(usuario.senha)
    dados_usuario = {
        "nome": usuario.nome.strip(),
        "email": email_normalizado,
        "senha": senha_criptografada,
        "tipo_perfil": PARTICIPANTE,  # cadastro público nunca cria admin/organizador
    }
    novo_doc = db.collection("usuarios").add(dados_usuario)
    _sincronizar_usuario_auth_emulator(
        uid=novo_doc[1].id,
        email=email_normalizado,
        senha=usuario.senha,
        nome=dados_usuario["nome"],
    )
    return {
        "id": novo_doc[1].id,
        "nome": dados_usuario["nome"],
        "email": email_normalizado,
        "tipo_perfil": PARTICIPANTE,
    }


@router.get(
    "/me",
    response_model=UsuarioResponse,
    summary="Obter próprio perfil",
    description="Retorna os dados do usuário autenticado pelo token JWT.",
    responses={
        401: {"description": "Token ausente, inválido ou expirado"},
        404: {"description": "Usuário não encontrado"},
    },
)
def obter_meu_perfil(current_user: dict = Depends(get_current_user)):
    """Rota obrigatória /usuarios/me que retorna os dados do próprio usuário autenticado."""
    usuario_id = current_user.get("usuario_id")
    if usuario_id:
        doc = db.collection("usuarios").document(usuario_id).get()
        if doc.exists:
            dados = doc.to_dict()
            return {
                "id": doc.id,
                "nome": dados.get("nome", ""),
                "email": dados.get("email", current_user.get("sub", "")),
                "tipo_perfil": dados.get("tipo_perfil", "participante"),
            }

    email = current_user.get("sub")
    docs = db.collection("usuarios").where("email", "==", email).limit(1).get()
    if not docs:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    doc = docs[0]
    dados = doc.to_dict()
    return {
        "id": doc.id,
        "nome": dados.get("nome", ""),
        "email": dados.get("email", email),
        "tipo_perfil": dados.get("tipo_perfil", "participante"),
    }


@router.get(
    "/",
    response_model=list[UsuarioResponse],
    summary="Listar usuários",
    description="Lista todos os usuários cadastrados (sem expor senhas). Restrito a Admin.",
    responses={
        401: {"description": "Token ausente ou inválido"},
        403: {"description": "Acesso restrito a Admin"},
    },
)
def listar_usuarios(current_user: dict = Depends(permissao("gerenciar_usuarios"))):
    docs = db.collection("usuarios").stream()
    lista = []
    for doc in docs:
        dados = doc.to_dict()
        dados.pop("senha", None)
        lista.append({"id": doc.id, **dados})
    return lista


@router.delete(
    "/{usuario_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Excluir usuário",
    description="Remove um usuário pelo ID. Restrito a Admin.",
    responses={
        204: {"description": "Usuário excluído com sucesso"},
        401: {"description": "Token ausente ou inválido"},
        403: {"description": "Acesso restrito a Admin"},
        404: {"description": "Usuário não encontrado"},
    },
)
def excluir_usuario(usuario_id: str, current_user: dict = Depends(permissao("gerenciar_usuarios"))):
    doc_ref = db.collection("usuarios").document(usuario_id)
    if not doc_ref.get().exists:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")
    doc_ref.delete()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{usuario_id}/perfil",
    response_model=UsuarioResponse,
    summary="Alterar perfil de usuário",
    description="Promove ou rebaixa o perfil de um usuário ('admin', 'organizador', 'participante'). Restrito a Admin.",
    responses={
        400: {"description": "Admin não pode remover o próprio perfil de admin"},
        401: {"description": "Token ausente ou inválido"},
        403: {"description": "Acesso restrito a Admin"},
        404: {"description": "Usuário não encontrado"},
        422: {"description": "Perfil inválido"},
    },
)
def alterar_perfil(
    usuario_id: str,
    dados: UsuarioPerfilUpdate,
    current_user: dict = Depends(permissao("gerenciar_usuarios")),
):
    """Somente Admin: promove ou rebaixa o perfil de um usuário (ex.: criar organizadores)."""
    if usuario_id == current_user.get("usuario_id") and dados.tipo_perfil != ADMIN:
        raise HTTPException(status_code=400, detail="Você não pode remover o seu próprio perfil de admin.")

    doc_ref = db.collection("usuarios").document(usuario_id)
    doc = doc_ref.get()
    if not doc.exists:
        raise HTTPException(status_code=404, detail="Usuário não encontrado")

    doc_ref.update({"tipo_perfil": dados.tipo_perfil})
    atual = doc.to_dict()
    return {
        "id": doc.id,
        "nome": atual.get("nome", ""),
        "email": atual.get("email", ""),
        "tipo_perfil": dados.tipo_perfil,
    }


@router.post(
    "/login",
    summary="Autenticar usuário (Login JWT)",
    description="Autentica via OAuth2 (informe o e-mail no campo `username`) e retorna um Bearer token JWT.",
    responses={
        401: {"description": "E-mail ou senha inválidos"},
    },
)
def login(form_data: OAuth2PasswordRequestForm = Depends()):
    """Endpoint de Login usando OAuth2PasswordRequestForm (username recebe o email)."""
    email_normalizado = form_data.username.strip().lower()
    docs = db.collection("usuarios").where("email", "==", email_normalizado).limit(1).get()
    if not docs:
        raise HTTPException(status_code=401, detail="E-mail ou senha inválidos")

    doc = docs[0]
    usuario_db = doc.to_dict()
    if not verify_password(form_data.password, usuario_db.get("senha", "")):
        raise HTTPException(status_code=401, detail="E-mail ou senha inválidos")

    token = create_access_token({
        "sub": usuario_db["email"],
        "usuario_id": doc.id,
        "tipo_perfil": usuario_db.get("tipo_perfil"),
    })
    return {"access_token": token, "token_type": "bearer"}


@router.post(
    "/esqueci-senha",
    summary="Solicitar recuperação de senha",
    description="Envia por SMTP um link temporário (15 min) para redefinir a senha, caso o e-mail esteja cadastrado.",
    responses={
        200: {"description": "Solicitação processada"},
        422: {"description": "Dados de entrada inválidos"},
    },
)
def esqueci_senha(dados: EsqueciSenhaRequest, request: Request, background_tasks: BackgroundTasks):
    email_normalizado = dados.email.strip().lower()
    docs = db.collection("usuarios").where("email", "==", email_normalizado).limit(1).get()
    if docs:
        doc = docs[0]
        usuario_db = doc.to_dict() or {}
        jti = str(uuid.uuid4())
        db.collection("usuarios").document(doc.id).update({"reset_jti": jti})

        reset_token = create_password_reset_token(
            email=email_normalizado,
            usuario_id=doc.id,
            jti=jti,
        )
        base_url = str(request.base_url).rstrip("/")
        link_recuperacao = f"{base_url}/login?reset_token={reset_token}"

        background_tasks.add_task(
            enviar_email_recuperacao_senha,
            email_destino=email_normalizado,
            nome_usuario=usuario_db.get("nome", "Usuário"),
            link_recuperacao=link_recuperacao,
        )

    return {
        "message": "Se o e-mail estiver cadastrado, enviaremos um link para redefinir sua senha."
    }


@router.post(
    "/redefinir-senha",
    summary="Redefinir senha com token",
    description="Valida o token de recuperação recebido por e-mail e atualiza a senha com hash bcrypt.",
    responses={
        200: {"description": "Senha redefinida com sucesso"},
        400: {"description": "Token inválido, expirado ou já utilizado"},
        404: {"description": "Usuário não encontrado"},
        422: {"description": "Nova senha inválida"},
    },
)
def redefinir_senha(dados: RedefinirSenhaRequest):
    try:
        payload = verify_password_reset_token(dados.token)
    except jwt.PyJWTError:
        raise HTTPException(status_code=400, detail="Token de recuperação inválido ou expirado.")

    usuario_id = payload.get("usuario_id")
    email = payload.get("sub")
    doc = db.collection("usuarios").document(usuario_id).get() if usuario_id else None
    if not doc or not doc.exists:
        docs = db.collection("usuarios").where("email", "==", email).limit(1).get()
        if not docs:
            raise HTTPException(status_code=404, detail="Usuário não encontrado.")
        doc = docs[0]

    usuario_db = doc.to_dict() or {}
    jti_atual = usuario_db.get("reset_jti")
    if jti_atual is not None and payload.get("jti") != jti_atual:
        raise HTTPException(status_code=400, detail="Este link de recuperação já foi utilizado ou substituído.")

    db.collection("usuarios").document(doc.id).update({
        "senha": get_password_hash(dados.nova_senha),
        "reset_jti": "USADO",
    })
    _sincronizar_usuario_auth_emulator(
        uid=doc.id,
        email=usuario_db.get("email", email),
        senha=dados.nova_senha,
        nome=usuario_db.get("nome"),
    )
    return {"message": "Senha redefinida com sucesso! Você já pode fazer login."}

