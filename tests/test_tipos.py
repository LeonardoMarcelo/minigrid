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
