"""Wrapper que integra um programa legado de linha de comando (requisito A).

O enunciado pede "um wrapper que integre ao MiniGrid um programa legado de
linha de comando já existente, tratando-o como um serviço como qualquer outro".
O programa é o ImageMagick, que nós não escrevemos, não controlamos e não
modificamos — só traduzimos.

O que o wrapper faz, e que estes testes verificam: monta a linha de comando a
partir de um dicionário de parâmetros, executa, captura saída e código de
retorno, e devolve o resultado no MESMO formato de qualquer tarefa nativa.
Essa última parte é o ponto todo: para o cliente, `imagem-convert` é
indistinguível de `monte_carlo_pi`.
"""

import pytest

from conftest import criar_png, dimensoes, rodar_um_bloco
from minigrid.middleware.wrapper_cli import (
    SERVICO_IMAGEM_CONVERT,
    ServicoLegado,
    registrar_no_catalogo,
)
from minigrid.tipos import TarefaExcedeuTempo


def test_wrapper_executa_binario_e_captura_saida():
    eco = ServicoLegado("eco", "/bin/echo", lambda p: [p["texto"]])
    r = eco.executar({"texto": "ola"})
    assert r.codigo_saida == 0 and r.saida.strip() == b"ola"


def test_wrapper_traduz_codigo_de_saida_nao_zero_em_erro():
    falso = ServicoLegado("falso", "/usr/bin/false", lambda _p: [])
    assert falso.executar({}).codigo_saida != 0


def test_wrapper_mede_a_duracao_da_chamada():
    """O interceptador mede o RPC; o wrapper mede o processo. São tempos diferentes."""
    eco = ServicoLegado("eco", "/bin/echo", lambda _p: ["x"])
    assert eco.executar({}).duracao_ms >= 0


def test_wrapper_respeita_limite_de_tempo():
    dorme = ServicoLegado("dorme", "/bin/sleep", lambda _p: ["30"])
    with pytest.raises(TarefaExcedeuTempo):
        dorme.executar({}, limite_segundos=1)


def test_wrapper_recusa_binario_que_nao_existe():
    """Erro de configuração tem de aparecer como erro, não como código 127 opaco."""
    from minigrid.middleware.wrapper_cli import ProgramaIndisponivel

    inexistente = ServicoLegado("fantasma", "/nao/existe/mesmo", lambda _p: [])
    assert not inexistente.disponivel()
    with pytest.raises(ProgramaIndisponivel):
        inexistente.executar({})


def test_convert_reduz_uma_imagem_de_verdade(tmp_path):
    """Pula se o ImageMagick não estiver instalado nesta máquina."""
    if not SERVICO_IMAGEM_CONVERT.disponivel():
        pytest.skip("ImageMagick ausente")
    entrada = criar_png(tmp_path, 200, 200)
    saida = tmp_path / "s.png"
    r = SERVICO_IMAGEM_CONVERT.executar(
        {"entrada": str(entrada), "saida": str(saida), "redimensionar": "50x50"}
    )
    assert r.codigo_saida == 0, r.erro
    assert dimensoes(saida) == (50, 50)


def test_servico_legado_aparece_no_catalogo_como_qualquer_outro(consul):
    registrar_no_catalogo(consul, SERVICO_IMAGEM_CONVERT)
    anuncio = consul.kv_ler("minigrid/catalogo/imagem-convert")
    assert anuncio["tipo"] == "legado"
    assert anuncio["interface"] == "linha de comando"


def test_converter_lote_retoma_do_ultimo_arquivo_confirmado(tmp_path):
    """Checkpoint por arquivo: o lote recomeça de onde parou, não do início.

    Este é o caso em que o requisito E encosta no mundo real: o arquivo
    parcial deixado pelo trabalhador que morreu é descartado, e o lote
    continua do último nome CONFIRMADO no checkpoint.
    """
    if not SERVICO_IMAGEM_CONVERT.disponivel():
        pytest.skip("ImageMagick ausente")
    from minigrid.tarefas_exemplo import converter_lote

    criar_png(tmp_path, 120, 120, "a.png")
    criar_png(tmp_path, 120, 120, "b.png")
    entrada = {
        "arquivos": ["a.png", "b.png"],
        "pasta": str(tmp_path),
        "redimensionar": "30x30",
    }
    _, novo = rodar_um_bloco(converter_lote, entrada, {"feitos": ["a.png"]})
    assert novo["feitos"] == ["a.png", "b.png"]


def test_converter_lote_produz_as_imagens_reduzidas(tmp_path):
    if not SERVICO_IMAGEM_CONVERT.disponivel():
        pytest.skip("ImageMagick ausente")
    from conftest import rodar_completo
    from minigrid.tarefas_exemplo import converter_lote

    criar_png(tmp_path, 120, 120, "a.png")
    resultado = rodar_completo(
        converter_lote,
        {"arquivos": ["a.png"], "pasta": str(tmp_path), "redimensionar": "30x30"},
    )
    assert resultado["convertidos"] == 1
    assert dimensoes(tmp_path / "saida" / "a.png") == (30, 30)


def test_checkpoint_do_converter_lote_e_neutro(tmp_path):
    if not SERVICO_IMAGEM_CONVERT.disponivel():
        pytest.skip("ImageMagick ausente")
    from minigrid.tarefas_exemplo import converter_lote
    from minigrid.tipos import validar_neutro

    criar_png(tmp_path, 60, 60, "a.png")
    _, estado = rodar_um_bloco(converter_lote, {"arquivos": ["a.png"], "pasta": str(tmp_path)})
    validar_neutro(estado)


def test_converter_lote_recebe_a_pasta_que_o_trabalhador_rebaixou(tmp_path, armazem):
    """O caminho de produção: imagem no armazém, convertida em qualquer nó.

    A tarefa não conhece o armazém — ela recebe `pasta` e trabalha. Quem
    baixa é o trabalhador, e é por isso que o lote pode migrar entre hosts
    que não compartilham disco.
    """
    if not SERVICO_IMAGEM_CONVERT.disponivel():
        pytest.skip("ImageMagick ausente")
    from conftest import rodar_completo
    from minigrid.tarefas_exemplo import converter_lote

    origem = criar_png(tmp_path, 100, 100, "foto.png")
    uri = armazem.gravar("entradas/foto.png", origem.read_bytes(), "image/png")
    assert uri.startswith("s3://")

    # Simula o que `_resolver_entrada` do trabalhador faz: materializa o blob
    # num diretório local e entrega o caminho à tarefa.
    local = tmp_path / "rebaixado"
    local.mkdir()
    (local / "foto.png").write_bytes(armazem.ler(uri))

    resultado = rodar_completo(
        converter_lote,
        {"arquivos": ["foto.png"], "pasta": str(local), "redimensionar": "25x25"},
    )
    assert resultado["convertidos"] == 1
    assert dimensoes(local / "saida" / "foto.png") == (25, 25)
