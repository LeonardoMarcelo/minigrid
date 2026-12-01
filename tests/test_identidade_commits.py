"""Garante que nenhum endereço de pessoa aparece no repositório.

Este é um repositório PÚBLICO. O endereço usado nos commits é o
`...@users.noreply.github.com` da conta GitHub do autor — ele não expõe
e-mail pessoal nem corporativo, e é exatamente para isto que o GitHub o
oferece. A configuração local do repositório o fixa, sobrepondo qualquer
`user.email` global da máquina.

**A regra é por lista de PERMITIDOS, não de proibidos**, e a escolha é
deliberada: uma lista de proibidos teria de escrever os endereços pessoais
aqui dentro, e este arquivo é versionado — o teste publicaria justamente o
que existe para proteger. Com permissão explícita, qualquer endereço novo
falha sem que nenhum deles precise ser nomeado, e o teste ainda pega os que
ninguém pensou em listar.

O que isto impede é a regressão silenciosa: a config local vive em
`.git/config`, que não é versionado e não vem num clone. Quem clonar e
commitar carrega o `user.email` global da sua máquina. O teste falha antes.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent

# O único endereço aceito como AUTOR dos commits.
AUTOR = "94540229+LeonardoMarcelo@users.noreply.github.com"

# Endereços que podem aparecer, e por quê. Nenhum identifica uma pessoa:
#   - o do autor, que é o `noreply` da conta GitHub;
#   - `noreply@github.com`, a plataforma, em merge feito pela interface;
#   - `noreply@anthropic.com`, atribuição de ferramenta no `Co-Authored-By`;
#   - os domínios de exemplo, que por definição não pertencem a ninguém.
PERMITIDOS = frozenset(
    {
        AUTOR.lower(),
        "noreply@github.com",
        "noreply@anthropic.com",
    }
)

# A RFC 2606 reserva `example.*` e o TLD `.invalid` justamente para
# documentação. Este projeto é escrito em português e usa a forma traduzida
# (`exemplo.com`, `exemplo.invalido`) de ponta a ponta — o README, o
# `terraform.tfvars` e o workflow de destruição, todos com o mesmo padrão.
# Liberar o sufixo mantém a convenção sem abrir a porta para endereço real.
# Domínios inteiros liberados, porque nenhum endereço neles identifica uma
# pessoa. `users.noreply.github.com` é o caso central: o GitHub o emite
# justamente para que o commit não carregue e-mail real, e aceitá-lo por
# domínio também cobre a forma ABREVIADA que aparece em comentário e em
# mensagem de commit — foi ela que reprovou a primeira versão deste teste,
# porque `...@users.noreply.github.com` casa como endereço próprio.
DOMINIOS_LIBERADOS = ("users.noreply.github.com",)

DOMINIOS_DE_EXEMPLO = (
    "example.com",
    "example.org",
    "example.net",
    "exemplo.com",
    "exemplo.org",
    "exemplo.invalido",
    ".invalid",
)

# Um endereço de verdade precisa de ponto no domínio, o que já descarta
# `amqp://minigrid:minigrid@rabbitmq:5672` e `@localhost`.
ENDERECO = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# Identidade de git mal configurado: vaza usuário e nome da máquina.
MAL_CONFIGURADO = ("@localhost", "root@", "@localdomain", "(none)")


def _git(*args: str) -> str:
    resultado = subprocess.run(["git", *args], cwd=RAIZ, capture_output=True, text=True, timeout=60)
    if resultado.returncode != 0:
        pytest.skip(f"git indisponível ou não é repositório: {resultado.stderr.strip()[:80]}")
    return resultado.stdout


def _historico_completo() -> bool:
    """`actions/checkout` clona com profundidade 1 por padrão.

    Num clone raso só há um commit para examinar, e afirmar que "todo o
    histórico está limpo" seria falso. O teste diz o que de fato verificou.
    """
    return not (RAIZ / ".git" / "shallow").exists()


def _nao_permitidos(texto: str) -> list[str]:
    achados = []
    for bruto in ENDERECO.findall(texto):
        endereco = bruto.lower()
        if endereco in PERMITIDOS:
            continue
        if any(endereco.endswith(d) for d in DOMINIOS_LIBERADOS + DOMINIOS_DE_EXEMPLO):
            continue
        achados.append(bruto)
    return achados


def test_email_configurado_e_o_do_autor() -> None:
    """A config LOCAL tem de fixar o endereço, não herdar o global.

    Pulado no CI, e não por conveniência: este guard protege QUEM VAI
    COMMITAR, e o runner nunca commita. O `actions/checkout` não traz
    `.git/config`, então exigir a config lá reprovaria todo push — foi o que
    aconteceu na primeira versão, nas duas arquiteturas.
    """
    if os.environ.get("CI"):
        pytest.skip("runner de CI não commita; o guard é para a máquina de quem desenvolve")

    local = subprocess.run(
        ["git", "config", "--local", "user.email"],
        cwd=RAIZ,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if local.returncode != 0 or not local.stdout.strip():
        pytest.fail(
            "nenhum user.email LOCAL neste repositório: os commits vão herdar "
            "o global da máquina, que pode ser corporativo. Rode:\n"
            f"  git config user.email {AUTOR}"
        )
    assert local.stdout.strip() == AUTOR


def test_nenhum_commit_carrega_endereco_nao_permitido() -> None:
    """Varre autor, committer, assunto e corpo de cada commit."""
    if not _historico_completo():
        pytest.skip("clone raso: só o último commit está disponível para varredura")

    sujos = []
    for linha in _git("log", "--format=%H%x09%an <%ae>%x09%cn <%ce>%x09%s%x09%b").splitlines():
        for achado in _nao_permitidos(linha):
            sujos.append(f"{linha[:12]}: {achado}")
    assert not sujos, "endereço não permitido no histórico:\n  " + "\n  ".join(sujos)


def test_nenhum_commit_tem_identidade_mal_configurada() -> None:
    """`root@` ou `@localhost` como autor vaza usuário e nome de máquina."""
    if not _historico_completo():
        pytest.skip("clone raso: só o último commit está disponível para varredura")

    bruto = _git("log", "--format=%H%x09%ae%x09%ce")
    sujos = [
        f"{linha[:12]} contém {proibido!r}"
        for linha in bruto.splitlines()
        for proibido in MAL_CONFIGURADO
        if proibido.lower() in linha.lower()
    ]
    assert not sujos, "identidade mal configurada:\n  " + "\n  ".join(sujos)


def test_todo_commit_e_do_mesmo_autor() -> None:
    if not _historico_completo():
        pytest.skip("clone raso: só o último commit está disponível para varredura")

    autores = {linha.strip() for linha in _git("log", "--format=%ae").splitlines() if linha.strip()}
    assert not autores - {AUTOR}, f"autores inesperados: {sorted(autores - {AUTOR})}"

    permitidos = {AUTOR, "noreply@github.com"}
    committers = {
        linha.strip() for linha in _git("log", "--format=%ce").splitlines() if linha.strip()
    }
    assert not committers - permitidos, f"committers inesperados: {sorted(committers - permitidos)}"


def test_nenhum_arquivo_versionado_cita_endereco_nao_permitido() -> None:
    """Varre o que foi PUBLICADO (`git ls-files`), não o diretório de trabalho.

    O `.env`, o `.conta-aws` e o `desc.md` são ignorados pelo git de propósito
    e não entram aqui — é correto que fiquem só na máquina.
    """
    achados = []
    for nome in _git("ls-files").splitlines():
        caminho = RAIZ / nome
        if not caminho.is_file():
            continue
        try:
            texto = caminho.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        achados += [f"{nome}: {a}" for a in _nao_permitidos(texto)]
    assert not achados, "endereço não permitido em arquivo versionado:\n  " + "\n  ".join(achados)
