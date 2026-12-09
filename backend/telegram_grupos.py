"""Bot do Telegram em grupos: consultas de mercado e alertas do grupo, ligado a uma usina por /conectar.

Sigilo: nada de posição nem dado pessoal sai no grupo. Comandos e botões daqui são uma lista fechada;
os pessoais (telegram_comandos.COMANDOS e BOTOES) nunca rodam em grupo.
Identidade é sempre o from.id de quem enviou. alert_rules.grupo_chat_id não é confiável (o usuário grava
direto pelo Supabase): toda regra passa por _regras ou _sanear, e só vale se o criador é da usina do grupo.
"""
import re

from fastapi import HTTPException

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_comandos as tc  # import circular: só usar dentro das funções
import telegram_fixar
import telegram_teclado
from routers import alertas as rotas_alertas

TIPOS_CHAT = ("group", "supergroup")
COMANDO_RE = re.compile(r"^/([^\s@/]+)(?:@(\w+))?(?:\s+(.*))?$", re.DOTALL)
UUID = r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
BOTAO_REGRA_RE = re.compile(r"(gpausar|greativar|gapagar|gconfirmar|gcancelar):" + UUID)
BOTAO_GRUPO_RE = re.compile(r"(gcon|gdes|gnao):" + UUID + r":([0-9]+)")  # usina e quem pediu
BOTAO_CONSULTA_RE = re.compile(r"gconsulta:(cotacao|briefing|semana|alertas)")
BOTOES_CONSULTA = [  # botões do menu (2x2), na mensagem; cada toque manda uma mensagem nova com o resultado
    [{"text": "Cotação", "callback_data": "gconsulta:cotacao"}, {"text": "Briefing", "callback_data": "gconsulta:briefing"}],
    [{"text": "Semana", "callback_data": "gconsulta:semana"}, {"text": "Alertas", "callback_data": "gconsulta:alertas"}],
]
COMANDOS = {"conectar", "desconectar", "cotacao", "briefing", "semana", "alerta", "alertas", "posicao", "fixar",
            "ajuda", "help", "start", "menu"}

LIMITE_PESSOA = (10, 60)
LIMITE_GRUPO = (30, 60)
MAX_LISTA = 40      # 80 botões; o Telegram aceita 100
NIVEL_MAXIMO = 1e9  # regra gravada direto no banco pode trazer qualquer número

AJUDA = (
    "Comandos neste grupo:\n\n"
    "/cotacao: preço do açúcar, do dólar e do petróleo\n"
    "/briefing: resumo do mercado e alertas do grupo\n"
    "/semana: mercado na semana\n"
    "/alerta: cria um alerta do grupo. Ex.: /alerta dolar acima 5,80\n"
    "/alertas: lista os alertas do grupo\n"
    "/desconectar: desliga o grupo da usina\n"
    "/ajuda: mostra esta lista\n\n"
    "Criar e mudar alertas é só para quem é da usina. Posição e fixação, só na conversa privada com o bot."
)
MSG_CONECTAR = (
    "Este grupo ainda não está ligado a uma usina. "
    "Alguém da usina, com o Telegram vinculado ao Impacto, deve enviar /conectar aqui."
)
MSG_JA_LIGADO = "Este grupo já está ligado a uma usina. Para trocar, alguém dela deve enviar /desconectar primeiro."
MSG_PRIVADO = "Por sigilo, isso só funciona na conversa privada com o bot."
MSG_START = (
    "Não vinculo contas em grupo, e esse código ficou visível aqui. "
    "Gere outro na tela de alertas do Impacto e envie na conversa privada com o bot."
)
MSG_ANONIMO = "Não sei quem enviou. Para isso, envie como você mesmo, não como administrador anônimo, canal ou bot."
MSG_VINCULE = (
    "Para isso, vincule o seu Telegram: abra a tela de alertas do Impacto, gere um código "
    "e envie na conversa privada com o bot."
)
MSG_OUTRA_USINA = "Só quem é da usina deste grupo pode fazer isso."
MSG_LIMITE_RESUMO = "Este grupo acabou de pedir esse resumo. Aguarde alguns minutos."
ERRO_REGRA = "Alerta sem efeito no grupo: quem criou não é da usina do grupo."
ERRO_ENVIO = "Falha no envio ao grupo do Telegram"


# ── Quem e onde ────────────────────────────────────────────────────────────────

def _remetente(de, sender_chat=None) -> int | None:
    """from.id de uma pessoa. None para bot, administrador anônimo ou mensagem em nome de canal."""
    if sender_chat or not isinstance(de, dict) or de.get("is_bot"):
        return None
    return de["id"] if isinstance(de.get("id"), int) and de["id"] > 0 else None


def _pessoa(quem: int | None) -> dict:
    if quem is None:
        raise HTTPException(403, MSG_ANONIMO)
    user = tc._usuario(quem)
    if not user:
        raise HTTPException(403, MSG_VINCULE)
    return user


def _grupo(chat_id: int) -> dict | None:
    linhas = market_cache.supa_client().table("telegram_grupos").select("*").eq("chat_id", chat_id).execute().data
    return linhas[0] if linhas else None


def _da_usina(quem: int | None, grupo: dict) -> dict:
    user = _pessoa(quem)
    if not alertas._membro(market_cache.supa_client(), user["id"], grupo["usina_id"]):
        raise HTTPException(403, MSG_OUTRA_USINA)
    return user


def _excesso(quem, chat_id: int) -> int:
    return tc._excesso("grupo_pessoa", quem, LIMITE_PESSOA) or tc._excesso("grupo", chat_id, LIMITE_GRUPO)


# ── Ligar e desligar ───────────────────────────────────────────────────────────

def _ligar(chat_id: int, usina_id: str, nome: str, user: dict):
    """(texto, botões). Ligar muda a lista do "/" do grupo."""
    try:
        market_cache.supa_client().table("telegram_grupos").insert(
            {"chat_id": chat_id, "usina_id": usina_id, "vinculado_por": user["id"]}).execute()
    except Exception:
        if _grupo(chat_id):  # corrida: outra pessoa ligou primeiro (chave primária)
            return MSG_JA_LIGADO, None
        raise
    telegram_teclado.atualizar_comandos()
    return f"Grupo ligado à usina {nome}. Envie /ajuda para ver os comandos.", BOTOES_CONSULTA


def _conectar(chat_id: int, quem: int | None):
    user = _pessoa(quem)
    usinas = telegram_fixar._usinas(user)
    if not usinas:
        return "Você não está associado a nenhuma usina.", None
    if len(usinas) == 1:
        ((uid, nome),) = usinas.items()
        return _ligar(chat_id, uid, nome, user)
    return "A qual usina ligar este grupo?", [
        [{"text": nome, "callback_data": f"gcon:{uid}:{quem}"}]
        for uid, nome in sorted(usinas.items(), key=lambda u: u[1])]


def _desconectar(chat_id: int, quem: int | None, grupo: dict):
    _da_usina(quem, grupo)
    alvo = f"{grupo['usina_id']}:{quem}"
    return "Desconectar este grupo da usina? Os alertas do grupo serão apagados.", [[
        {"text": "Sim, desconectar", "callback_data": f"gdes:{alvo}"},
        {"text": "Cancelar", "callback_data": f"gnao:{alvo}"},
    ]]


def _migrar(velho, novo) -> None:
    """Grupo promovido a supergrupo: muda de chat_id. As regras acompanham (ON UPDATE CASCADE)."""
    if isinstance(velho, int) and isinstance(novo, int):
        market_cache.supa_client().table("telegram_grupos").update({"chat_id": novo}).eq("chat_id", velho).execute()


# ── Alertas do grupo ───────────────────────────────────────────────────────────

def _sanear(regra: dict) -> dict | None:
    """Regra que pode aparecer no grupo, com params validados. None para as demais (ex.: % fixado da safra)."""
    if regra["tipo"] != "preco_cruza" or not alertas.TICKER_RE.fullmatch(regra["ticker"]):
        return None
    try:
        params = alertas.validar_params("preco_cruza", regra["params"])
    except Exception:
        return None
    return {**regra, "params": params} if params["nivel"] <= NIVEL_MAXIMO else None


def _regras(grupo: dict) -> list[dict]:
    """Regras do grupo, com `vale` (o criador é da usina). As que valem vêm primeiro."""
    db = market_cache.supa_client()
    membros = {a["user_id"] for a in
               db.table("user_usinas").select("user_id").eq("usina_id", grupo["usina_id"]).execute().data or []}
    linhas = db.table("alert_rules").select("*").eq("grupo_chat_id", grupo["chat_id"]).execute().data or []
    regras = [{**r, "vale": r["user_id"] in membros} for r in map(_sanear, linhas) if r]
    return sorted(regras, key=lambda r: (not r["vale"], r.get("created_at") or ""))


def _alertas(grupo: dict):
    regras = _regras(grupo)
    if not regras:
        return "O grupo não tem alertas. Para criar um: /alerta dolar acima 5,80", None
    linhas, botoes = ["Alertas do grupo:", ""], []
    for i, r in enumerate(regras[:MAX_LISTA], start=1):
        estado = "ativo" if r["ativo"] else "pausado"
        linhas.append(f"{i}. {tc._descrever(r)} "
                      f"({estado if r['vale'] else 'sem efeito: quem criou saiu da usina'})")
        apagar = {"text": f"Apagar {i}", "callback_data": f"gapagar:{r['id']}"}
        botoes.append([
            {"text": f"{'Pausar' if r['ativo'] else 'Reativar'} {i}",
             "callback_data": f"{'gpausar' if r['ativo'] else 'greativar'}:{r['id']}"},
            apagar,
        ] if r["vale"] else [apagar])
    if len(regras) > MAX_LISTA:
        linhas.append(f"E mais {len(regras) - MAX_LISTA}.")
    return "\n".join(linhas), botoes


def enviar_alerta(db, regra: dict, texto: str) -> None:
    """Envio do alerta disparado. Levanta RuntimeError com texto fixo; nunca cai para o e-mail ou o privado."""
    grupo = _grupo(regra["grupo_chat_id"])
    if not grupo or not _sanear(regra) or not alertas._membro(db, regra["user_id"], grupo["usina_id"]):
        raise RuntimeError(ERRO_REGRA)
    try:
        telegram_bot.enviar_mensagem(grupo["chat_id"], texto)
    except telegram_bot.TelegramNaoConfigurado as exc:
        raise RuntimeError(str(exc))
    except Exception as exc:  # o texto original pode trazer a URL com o token
        tc._registrar(exc)
        raise RuntimeError(ERRO_ENVIO) from None


# ── Consultas ──────────────────────────────────────────────────────────────────

def _briefing(grupo: dict):
    if tc._excesso("briefing", grupo["chat_id"], tc.LIMITE_BRIEFING):
        return MSG_LIMITE_RESUMO, None
    hoje = tc._hoje()
    ontem = briefing.ultimo_dia_util_anterior(hoje)
    return tc._texto_briefing(_eventos(grupo, ontem), hoje, ontem), None


def _eventos(grupo: dict, ontem) -> list[dict]:
    tickers = {r["id"]: r["ticker"] for r in _regras(grupo) if r["vale"]}
    if not tickers:
        return []
    eventos = (
        market_cache.supa_client().table("alert_events").select("rule_id, mensagem")
        .in_("rule_id", list(tickers)).eq("dia", ontem.isoformat()).execute().data or []
    )
    # Só mensagem de preço: a regra pode ter sido de outro tipo quando disparou.
    return [e for e in eventos if e["mensagem"].startswith(f"{tickers[e['rule_id']]} último preço ")]


def enviar_briefings(db, grupos: list[dict], comum: dict, hoje, ontem) -> dict:
    """Briefing diário nos grupos ligados (job das 8h02). Só mercado e alertas do grupo; um por dia."""
    resumo = {"enviados": 0, "erros": 0}
    dia = hoje.isoformat()
    for g in grupos:
        try:
            texto, anterior = tc._texto_briefing(_eventos(g, ontem), hoje, ontem, comum), g.get("briefing_ultimo_envio")
            if not briefing.reservar(db, "telegram_grupos", "chat_id", g["chat_id"], "briefing_ultimo_envio", dia):
                continue  # outra rodada já enviou ou está enviando
            try:
                telegram_bot.enviar_mensagem(g["chat_id"], texto)
            except Exception:
                briefing.liberar(db, "telegram_grupos", "chat_id", g["chat_id"], "briefing_ultimo_envio", dia, anterior)
                raise
            resumo["enviados"] += 1
        except Exception as exc:  # o texto pode trazer a URL com o token
            tc._registrar(exc)
            resumo["erros"] += 1
    return resumo


def _semana(grupo: dict):
    import resumo_semanal  # ele importa telegram_comandos
    if tc._excesso("semana", grupo["chat_id"], tc.LIMITE_BRIEFING):
        return MSG_LIMITE_RESUMO, None
    hoje = tc._hoje()
    return "\n".join(resumo_semanal.linhas_mercado(hoje, resumo_semanal.mercado(hoje))), None


# ── Comandos ───────────────────────────────────────────────────────────────────

def _executar(chat_id: int, quem: int | None, nome: str, args: str):
    """(texto, botões)."""
    if nome == "start" and args:
        return MSG_START, None
    if nome == "menu":
        telegram_teclado.atualizar_comandos()
    grupo = _grupo(chat_id)
    if nome == "conectar":
        return (MSG_JA_LIGADO, None) if grupo else _conectar(chat_id, quem)
    if not grupo:
        return MSG_CONECTAR, None
    if nome in ("posicao", "fixar"):
        return MSG_PRIVADO, None
    if nome == "desconectar":
        return _desconectar(chat_id, quem, grupo)
    if nome == "cotacao":
        return tc._cotacao({}, chat_id, "")
    if nome == "briefing":
        return _briefing(grupo)
    if nome == "semana":
        return _semana(grupo)
    if nome == "alerta":
        return tc._alerta(_da_usina(quem, grupo), chat_id, args, grupo_chat_id=chat_id)
    if nome == "alertas":
        return _alertas(grupo)
    return AJUDA, BOTOES_CONSULTA  # ajuda, help, start e menu


def tratar_mensagem(mensagem: dict) -> None:
    """Mensagem fora da conversa privada. Roda depois da resposta do webhook e nunca levanta exceção."""
    try:
        chat_id = mensagem["chat"]["id"]
        if mensagem["chat"].get("type") not in TIPOS_CHAT:
            return
        if "migrate_to_chat_id" in mensagem:
            return _migrar(chat_id, mensagem["migrate_to_chat_id"])
        if "migrate_from_chat_id" in mensagem:
            return _migrar(mensagem["migrate_from_chat_id"], chat_id)
        texto = mensagem.get("text")
        m = COMANDO_RE.match(texto.strip()) if isinstance(texto, str) else None
        nome = tc._normalizar(m.group(1)) if m else None
        if nome not in COMANDOS:
            return
        if m.group(2) and m.group(2).lower() != telegram_bot.username():
            return  # comando para outro bot (ou não deu para saber o nosso nome)
        de, sender_chat = mensagem.get("from"), mensagem.get("sender_chat")
        excesso = _excesso(((sender_chat or de) or {}).get("id"), chat_id)
        if excesso:
            if excesso == 1:
                tc._seguro(tc._enviar, chat_id, tc.MSG_LIMITE)
            return
    except Exception as exc:
        return tc._registrar(exc)
    resposta, botoes = tc.MSG_FALHA, None
    try:
        resposta, botoes = _executar(chat_id, _remetente(de, sender_chat), nome, (m.group(3) or "").strip())
    except HTTPException as exc:  # texto em português, pensado para o usuário
        resposta = str(exc.detail)
    except Exception as exc:
        tc._registrar(exc)
    tc._seguro(tc._enviar, chat_id, resposta, botoes)


# ── Botões ─────────────────────────────────────────────────────────────────────

def tratar_botao(callback: dict) -> str:
    """Botão tocado em grupo; devolve o aviso curto. Botão pessoal só orienta. Exceções: telegram_comandos."""
    mensagem, dados = callback["message"], callback["data"]
    regra, ligacao = BOTAO_REGRA_RE.fullmatch(dados), BOTAO_GRUPO_RE.fullmatch(dados)
    consulta = BOTAO_CONSULTA_RE.fullmatch(dados)
    if not (regra or ligacao or consulta):
        return MSG_PRIVADO
    chat_id, quem = mensagem["chat"]["id"], _remetente(callback["from"])
    if _excesso(quem, chat_id):
        return tc.MSG_LIMITE
    if consulta:  # mesmo resultado do comando, em mensagem nova; a do menu fica como está
        resposta, botoes = _executar(chat_id, quem, consulta.group(1), "")
        tc._enviar(chat_id, resposta, botoes)  # falha de envio sobe até tc.tratar_botao, que avisa MSG_FALHA
        return ""
    if regra:
        texto, botoes, aviso = _botao_regra(chat_id, quem, *regra.groups())
    else:
        acao, usina_id, dono = ligacao.groups()
        if dono != str(quem):
            return "Só quem pediu pode usar este botão."
        texto, botoes = _botao_ligacao(chat_id, quem, acao, usina_id)
        aviso = texto
    if texto:
        tc._seguro(telegram_bot.editar_mensagem, chat_id, mensagem["message_id"], texto,
                   {"inline_keyboard": botoes or []})
    return aviso


def _botao_ligacao(chat_id: int, quem: int | None, acao: str, usina_id: str):
    """(texto, botões)."""
    if acao == "gnao":
        return "Nada mudou.", None
    grupo = _grupo(chat_id)
    if acao == "gcon":
        if grupo:
            return MSG_JA_LIGADO, None
        user = _pessoa(quem)
        nome = telegram_fixar._usinas(user).get(usina_id)
        return _ligar(chat_id, usina_id, nome, user) if nome else (MSG_OUTRA_USINA, None)
    if not grupo or grupo["usina_id"] != usina_id:
        return "Este pedido não vale mais.", None
    _da_usina(quem, grupo)
    (market_cache.supa_client().table("telegram_grupos").delete()
     .eq("chat_id", chat_id).eq("usina_id", usina_id).execute())  # as regras vão junto (ON DELETE CASCADE)
    return "Grupo desconectado. Os alertas do grupo foram apagados.", None


def _botao_regra(chat_id: int, quem: int | None, acao: str, rule_id: str) -> tuple[str, list | None, str]:
    """(texto novo da mensagem, botões, aviso)."""
    grupo = _grupo(chat_id)
    if not grupo:
        raise HTTPException(404, MSG_CONECTAR)
    _da_usina(quem, grupo)
    if acao == "gcancelar":
        return "Nada foi apagado.", None, ""
    regra = next((r for r in _regras(grupo) if r["id"] == rule_id), None)
    if not regra:
        raise HTTPException(404, "Alerta não encontrado.")
    if acao == "gapagar":
        tc._enviar(chat_id, f"Apagar este alerta do grupo?\n{tc._descrever(regra)}", [[
            {"text": "Sim, apagar", "callback_data": f"gconfirmar:{rule_id}"},
            {"text": "Cancelar", "callback_data": f"gcancelar:{rule_id}"},
        ]])
        return "", None, ""
    dono = {"id": regra["user_id"]}  # quem é da usina mexe na regra do grupo criada por outra pessoa
    if acao == "gconfirmar":
        rotas_alertas.apagar(rule_id, dono)
        return "Alerta apagado.", None, "Alerta apagado."
    rotas_alertas.alterar(rule_id, rotas_alertas.RegraPatch(ativo=acao == "greativar"), dono)
    return (*_alertas(grupo), "Alerta pausado." if acao == "gpausar" else "Alerta reativado.")
