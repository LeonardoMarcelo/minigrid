"""Repositório de checkpoints (requisito E).

O checkpoint é o que permite uma tarefa interrompida retomar em outro nó, de
outra arquitetura. Duas responsabilidades são testadas aqui:

- Guardar e devolver o ponto de verificação com seus metadados.
- RECUSAR, antes de gravar, qualquer estado que não atravesse uma troca de
  arquitetura. Validar na leitura seria tarde: o dado já estaria lá.
"""

import pytest

from minigrid.tipos import CheckpointNaoNeutro

pytestmark = pytest.mark.integracao


def test_checkpoint_salvo_volta_com_os_metadados(repo):
    repo.salvar("t1", {"bloco": 3}, "0.30", "trab-arm", "aarch64")
    c = repo.carregar("t1")
    assert c.estado == {"bloco": 3} and c.progresso == "0.30"
    assert c.trabalhador == "trab-arm" and c.arquitetura == "aarch64"


def test_salvar_estado_nao_neutro_e_recusado_antes_de_gravar(repo):
    with pytest.raises(CheckpointNaoNeutro):
        repo.salvar("t2", {"acertos": 0.5}, "0.10", "t", "x86_64")
    assert repo.carregar("t2") is None


def test_carregar_checkpoint_inexistente_devolve_none(repo):
    """Foco de revisão 3, primeira metade."""
    assert repo.carregar("nunca-existiu") is None


def test_carregar_checkpoint_com_json_invalido_devolve_none(repo, consul):
    """Foco de revisão 3, segunda metade: a tarefa reinicia, não estoura.

    Checkpoint corrompido é pior que checkpoint ausente se a diferença fizer o
    trabalhador morrer: a tarefa reentraria na fila, morreria de novo, e o
    sistema entraria em laço. Devolver None faz a tarefa recomeçar do zero —
    desperdício de computação, não falha em cascata.
    """
    consul.kv_escrever_cru("minigrid/checkpoints/t3", "{isso nao e json")
    assert repo.carregar("t3") is None


def test_checkpoint_sobrescrito_guarda_o_mais_recente(repo):
    repo.salvar("t4", {"bloco": 1}, "0.10", "trab-a", "x86_64")
    repo.salvar("t4", {"bloco": 7}, "0.70", "trab-b", "aarch64")
    c = repo.carregar("t4")
    assert c.estado == {"bloco": 7} and c.trabalhador == "trab-b"


def test_remover_apaga_o_checkpoint(repo):
    repo.salvar("t5", {"bloco": 1}, "0.10", "t", "x86_64")
    repo.remover("t5")
    assert repo.carregar("t5") is None


def test_checkpoint_escrito_por_arquitetura_diferente_e_legivel(repo):
    """O cerne do requisito E: quem escreveu não condiciona quem lê.

    O trabalhador aarch64 grava, o trabalhador x86_64 carrega e continua. Não
    há conversão no caminho — é a disciplina de serialização que torna isso
    verdade, e `validar_neutro` que a sustenta.
    """
    repo.salvar("t6", {"bloco": 9, "acertos": 4242, "pi": "3.141593"}, "0.90", "arm", "aarch64")
    c = repo.carregar("t6")
    assert c.estado == {"bloco": 9, "acertos": 4242, "pi": "3.141593"}
    assert c.arquitetura == "aarch64"


def test_progresso_e_string_de_duas_casas_para_comparacao_lexicografica(repo):
    """Progresso é string por neutralidade, e de formato fixo por ordenação.

    Com duas casas sempre, "0.30" < "0.90" < "1.00" como texto. Sem o formato
    fixo, "0.9" compararia maior que "0.10" e o teste de migração que verifica
    "o progresso não voltou a zero" passaria a mentir.
    """
    repo.salvar("t7", {"b": 1}, "0.30", "t", "x86_64")
    assert repo.carregar("t7").progresso == "0.30"
    assert "0.30" < "0.90" < "1.00"
