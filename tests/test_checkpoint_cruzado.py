"""Checkpoint que atravessa troca de arquitetura (requisito E).

Este arquivo testa a única propriedade de que a migração entre arquiteturas
heterogêneas depende: um checkpoint escrito em uma arquitetura tem de ser
retomável na outra, sem conversão no caminho.

A verificação é feita de fora para dentro, em contêineres de plataformas
diferentes — `docker run --platform`. Testar isso em processo só provaria que
JSON é JSON; rodar de verdade em `linux/amd64` e `linux/arm64` prova que a
disciplina de serialização aguenta a troca.

O terceiro teste é o mais severo: ele percorre as tarefas de exemplo e exige
que NENHUM checkpoint delas contenha ponto flutuante. É a regra que sustenta
tudo o mais, e um `float` que escape aqui passaria em todos os outros testes.
"""

import json
import os
import pathlib
import shutil
import subprocess

import pytest

from conftest import rodar_um_bloco
from minigrid.tarefas_exemplo import contar_primos, monte_carlo_pi
from minigrid.tipos import CheckpointNaoNeutro, validar_neutro

OUTRA_PLATAFORMA = {"linux/amd64": "linux/arm64", "linux/arm64": "linux/amd64"}

# Programas que rodam DENTRO dos contêineres, executando código real do
# MiniGrid — o repositório é montado em /app e entra no PYTHONPATH.
#
# A versão anterior destes programas serializava um dicionário escrito à mão e
# incrementava um campo. Eles não importavam `minigrid`, então provavam que
# `json.dumps` do CPython preserva tipos entre duas arquiteturas: verdadeiro,
# e nada a ver com o requisito. Apagar `minigrid/middleware/checkpoints.py`
# inteiro os deixava verdes.
#
# Agora usam `monte_carlo_pi.executar`, `validar_neutro` e `Checkpoint` de
# verdade. `tipos.py` e as tarefas de exemplo são stdlib puro, então importam
# num `python:3.12-slim` sem instalar dependência nenhuma.

PROGRAMA_ESCREVER = """
import json, platform, sys
sys.path.insert(0, "/app")
from minigrid.tarefas_exemplo import monte_carlo_pi
from minigrid.tipos import Checkpoint, validar_neutro

# Executa a tarefa REAL e para no primeiro checkpoint, como o trabalhador faz.
class Parou(Exception):
    pass

capturado = {}

def salvar(estado, progresso):
    # A validação REAL, na gravação — é o ponto do requisito.
    validar_neutro(estado)
    capturado["estado"] = estado
    capturado["progresso"] = progresso
    raise Parou()

try:
    monte_carlo_pi.executar({"amostras": 40000, "semente": 7}, {}, salvar)
except Parou:
    pass

# E a serialização REAL do Checkpoint, não um json.dumps avulso.
ponto = Checkpoint(
    estado=capturado["estado"],
    progresso=capturado["progresso"],
    instante="2026-12-01T00:00:00+00:00",
    trabalhador="escritor",
    arquitetura=platform.machine(),
)
print(json.dumps({"arquitetura": platform.machine(), "checkpoint": ponto.para_json()}))
"""

PROGRAMA_RETOMAR = """
import json, platform, sys
sys.path.insert(0, "/app")
from minigrid.tarefas_exemplo import monte_carlo_pi
from minigrid.tipos import Checkpoint, validar_neutro

recebido = json.loads(sys.argv[1])
ponto = Checkpoint.de_json(recebido["checkpoint"])

# O estado que veio da outra arquitetura ainda é neutro depois da viagem?
validar_neutro(ponto.estado)

# Retoma a tarefa REAL do estado recebido e a leva até o fim.
resultado = monte_carlo_pi.executar(
    {"amostras": 40000, "semente": 7}, ponto.estado, lambda e, p: validar_neutro(e)
)
print(json.dumps({
    "arquitetura_leitora": platform.machine(),
    "arquitetura_escritora": recebido["arquitetura"],
    "estado_recebido": ponto.estado,
    "resultado": resultado,
}))
"""


def _docker_disponivel() -> bool:
    if shutil.which("docker") is None:
        return False
    return (
        subprocess.run(["docker", "info"], capture_output=True, timeout=30, check=False).returncode
        == 0
    )


def _raiz_do_repositorio() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent.parent


def _rodar_em(plataforma: str, programa: str, *argumentos: str) -> dict:
    """Roda um programa Python dentro de um contêiner da plataforma dada.

    O repositório entra montado em `/app`, somente leitura, para o programa
    importar o `minigrid` de verdade.
    """
    resultado = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--platform",
            plataforma,
            "-v",
            f"{_raiz_do_repositorio()}:/app:ro",
            "python:3.12-slim",
            "python",
            "-c",
            programa,
            *argumentos,
        ],
        capture_output=True,
        timeout=300,
        check=False,
    )
    if resultado.returncode != 0:
        erro = resultado.stderr.decode(errors="replace")
        # Distinguir "esta máquina não roda a outra arquitetura" de "o código
        # do MiniGrid quebrou lá dentro". Antes, QUALQUER falha virava `skip`:
        # o teste central do requisito E podia desaparecer em silêncio, e era o
        # único pulo do projeto sem guarda no CI.
        indisponivel = (
            "exec format error" in erro
            or "no matching manifest" in erro
            or "cannot be used on this" in erro
            or "Unable to find image" in erro
        )
        if indisponivel:
            pytest.skip(f"a plataforma {plataforma} não roda nesta máquina: {erro[:160]}")
        raise AssertionError(
            f"o programa falhou DENTRO do contêiner {plataforma} — isto é defeito do "
            f"MiniGrid, não indisponibilidade de plataforma:\n{erro[-1500:]}"
        )
    return json.loads(resultado.stdout.decode())


@pytest.mark.integracao
@pytest.mark.parametrize("plataforma", ["linux/amd64", "linux/arm64"])
def test_checkpoint_escrito_em_uma_arquitetura_retoma_na_outra(plataforma):
    """O cerne do requisito E, verificado em arquiteturas de verdade.

    Uma das duas é nativa nesta máquina e a outra é traduzida por QEMU. Qual é
    qual depende do host, e é justamente isso que o teste prova ser
    irrelevante: a identidade do checkpoint não depende de quem o escreveu.
    """
    if not _docker_disponivel():
        pytest.skip("Docker indisponível")

    escrito = _rodar_em(plataforma, PROGRAMA_ESCREVER)
    retomado = _rodar_em(OUTRA_PLATAFORMA[plataforma], PROGRAMA_RETOMAR, json.dumps(escrito))

    assert retomado["arquitetura_escritora"] != retomado["arquitetura_leitora"], (
        "as duas execuções caíram na mesma arquitetura; o teste não provou nada"
    )

    # O checkpoint foi produzido pela tarefa de verdade, validado pela
    # `validar_neutro` de verdade, e serializado pelo `Checkpoint` de verdade.
    estado = retomado["estado_recebido"]
    assert estado["bloco"] > 0, "a tarefa real não produziu progresso antes do checkpoint"
    assert isinstance(estado["acertos"], int)
    assert isinstance(estado["feitas"], int)

    # E o resultado da retomada na OUTRA arquitetura é idêntico ao de uma
    # execução contínua nesta máquina. É a afirmação que importa: migrar entre
    # arquiteturas não muda o resultado.
    continuo = monte_carlo_pi.executar({"amostras": 40000, "semente": 7}, {}, lambda e, p: None)
    assert retomado["resultado"]["pi"] == continuo["pi"], (
        f"retomar na outra arquitetura mudou o resultado: "
        f"{retomado['resultado']['pi']} contra {continuo['pi']} de uma execução contínua"
    )
    assert retomado["resultado"]["acertos"] == continuo["acertos"]


@pytest.mark.integracao
def test_as_duas_arquiteturas_sao_de_fato_diferentes():
    """Guarda contra um falso positivo silencioso.

    Se o `--platform` fosse ignorado — por falta de binfmt, por exemplo — os
    testes acima rodariam duas vezes na mesma arquitetura e passariam sem
    provar nada. Este teste falha nesse caso, em vez de deixar passar.
    """
    if not _docker_disponivel():
        pytest.skip("Docker indisponível")

    amd = _rodar_em("linux/amd64", PROGRAMA_ESCREVER)["arquitetura"]
    arm = _rodar_em("linux/arm64", PROGRAMA_ESCREVER)["arquitetura"]
    assert amd != arm, f"as duas plataformas reportaram {amd}; a emulação não está ativa"
    assert {amd, arm} == {"x86_64", "aarch64"}


def test_nenhum_checkpoint_das_tarefas_de_exemplo_contem_float():
    """A regra que sustenta tudo o mais.

    Um `float` que escapasse para o estado passaria em todos os outros testes
    — JSON aceita, o Consul aceita, a retomada funciona na mesma máquina — e
    quebraria só na migração entre arquiteturas, em produção, no meio da
    demonstração.
    """
    for tarefa, entrada in (
        (monte_carlo_pi, {"amostras": 200000, "semente": 7}),
        (contar_primos, {"inicio": 2, "fim": 30000}),
    ):
        _, estado = rodar_um_bloco(tarefa, entrada)
        assert estado is not None, f"{tarefa.__name__} não salvou checkpoint"
        validar_neutro(estado)


def test_converter_lote_tambem_tem_checkpoint_neutro(tmp_path):
    from conftest import criar_png
    from minigrid.middleware.wrapper_cli import SERVICO_IMAGEM_CONVERT

    if not SERVICO_IMAGEM_CONVERT.disponivel():
        pytest.skip("ImageMagick ausente")
    from minigrid.tarefas_exemplo import converter_lote

    criar_png(tmp_path, 60, 60, "a.png")
    _, estado = rodar_um_bloco(converter_lote, {"arquivos": ["a.png"], "pasta": str(tmp_path)})
    validar_neutro(estado)


def test_a_validacao_pegaria_um_float_escondido():
    """O teste do teste: a regra só vale se a verificação de fato recusar."""
    with pytest.raises(CheckpointNaoNeutro):
        validar_neutro({"bloco": 1, "aninhado": {"lista": [1, 2, 3.5]}})


@pytest.mark.skipif(
    not os.environ.get("MEDIR_AMBIENTES"),
    reason="medição demora; rode com MEDIR_AMBIENTES=1",
)
def test_medicao_de_ambientes_produz_a_tabela():
    """A tabela do requisito D sai de `scripts/medir-ambientes.sh`."""
    resultado = subprocess.run(
        ["bash", "scripts/medir-ambientes.sh"], capture_output=True, timeout=900, check=False
    )
    assert resultado.returncode == 0, resultado.stderr.decode(errors="replace")[:500]
    assert "| Ambiente" in resultado.stdout.decode()
