"""Tipos do domínio do MiniGrid.

O teste mais importante deste arquivo é o da neutralidade de arquitetura do
checkpoint: é a propriedade que permite uma tarefa interrompida num nó aarch64
retomar num nó x86_64 (requisito E do enunciado).
"""

import pytest

from minigrid.tipos import (
    Afinidade,
    CheckpointNaoNeutro,
    DescritorTarefa,
    Estado,
    Runtime,
    validar_neutro,
)


def test_estados_sao_os_cinco_literais_do_enunciado():
    assert [e.value for e in Estado] == [
        "recebida",
        "em_execucao",
        "concluida",
        "migrada",
        "falhou",
    ]


def test_descritor_sobrevive_a_ida_e_volta_em_json():
    d = DescritorTarefa(
        id_tarefa="t1",
        runtime=Runtime.PYTHON,
        afinidade=Afinidade.QUALQUER,
        codigo="x = 1",
        ponto_de_entrada="executar",
        entrada={"n": 10},
    )
    assert DescritorTarefa.de_json(d.para_json()) == d


def test_validar_neutro_aceita_tipos_textuais_e_inteiros():
    validar_neutro({"bloco": 3, "nome": "pi", "feitos": ["a"], "ok": True, "x": None})


def test_validar_neutro_recusa_float_porque_depende_de_representacao_binaria():
    with pytest.raises(CheckpointNaoNeutro):
        validar_neutro({"acertos": 1.5})


def test_validar_neutro_recusa_objeto_arbitrario():
    with pytest.raises(CheckpointNaoNeutro):
        validar_neutro({"obj": object()})


def test_validar_neutro_desce_em_estruturas_aninhadas():
    with pytest.raises(CheckpointNaoNeutro):
        validar_neutro({"a": {"b": [1, 2.5]}})


@pytest.mark.parametrize("valor", [2**63, 2**70, -(2**63) - 1])
def test_validar_neutro_recusa_inteiro_que_nao_cabe_no_outro_lado(valor):
    """Simetria com o Java: `int` em Python tem precisão arbitrária, `long` não.

    Este era o furo mais sutil da neutralidade. `validar_neutro` aceitava
    qualquer `int`, porque em Python qualquer `int` é representável. O lado
    Java aceita `Integer`, `Long` e `Short` — e o Jackson devolve `BigInteger`
    para valores acima de 2^63, que caem no `throw` final de `validarNeutro`.

    O efeito: um somatório que acumulasse além de 2^63 gravava checkpoint
    "neutro" com sucesso no nó Python e MATAVA a tarefa ao ser retomada num nó
    JVM — com a mensagem culpando o checkpoint, não quem o escreveu. Recusar na
    GRAVAÇÃO é o que faz a promessa de neutralidade ser verdadeira nos dois
    sentidos.
    """
    with pytest.raises(CheckpointNaoNeutro) as erro:
        validar_neutro({"acumulado": valor})
    assert "64" in str(erro.value)


@pytest.mark.parametrize("valor", [0, 1, -1, 2**63 - 1, -(2**63)])
def test_validar_neutro_aceita_inteiro_que_cabe_em_64_bits(valor):
    """A fronteira exata, nos dois extremos: o que o Java representa, passa."""
    validar_neutro({"acumulado": valor})


def test_validar_neutro_nomeia_a_tupla_como_problema_proprio():
    """A tupla tem mensagem dedicada, e nenhum teste a alcançava.

    Ela cai num `raise` próprio, com explicação específica (não sobrevive à
    ida e volta em JSON — volta como lista). Sem este teste, quem apagasse esse
    ramo veria a tupla cair no erro genérico e a suíte continuaria verde.
    """
    with pytest.raises(CheckpointNaoNeutro) as erro:
        validar_neutro({"par": (1, 2)})
    assert "tuple" in str(erro.value)
    assert "JSON" in str(erro.value)
