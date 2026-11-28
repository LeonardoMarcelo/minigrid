"""Armazém de blobs: onde entradas e resultados binários das tarefas moram.

Duas propriedades aqui não são detalhe de implementação, são requisito:

- A ida e volta tem de ser byte a byte idêntica, porque o que passa por aqui é
  imagem, não texto.
- Gravar duas vezes no mesmo caminho tem de SOBRESCREVER. É disso que depende a
  idempotência do resultado quando o broker reentrega a mesma tarefa
  (Foco de revisão 2).
"""

import pytest

pytestmark = pytest.mark.integracao


def test_blob_volta_identico(armazem):
    uri = armazem.gravar("entradas/t1", b"\x89PNG\r\n\x1a\n\x00\xff", "image/png")
    assert armazem.ler(uri) == b"\x89PNG\r\n\x1a\n\x00\xff"
    assert uri == "s3://minigrid/entradas/t1"


def test_gravar_duas_vezes_no_mesmo_caminho_sobrescreve(armazem):
    armazem.gravar("resultados/t1", b"primeiro", "text/plain")
    armazem.gravar("resultados/t1", b"segundo", "text/plain")
    assert armazem.ler("s3://minigrid/resultados/t1") == b"segundo"


def test_existe_distingue_gravado_de_ausente(armazem):
    armazem.gravar("entradas/existe", b"x", "text/plain")
    assert armazem.existe("s3://minigrid/entradas/existe")
    assert not armazem.existe("s3://minigrid/entradas/nunca-gravado")


def test_ler_blob_ausente_levanta_erro_do_dominio(armazem):
    from minigrid.middleware.blobs import BlobNaoEncontrado

    with pytest.raises(BlobNaoEncontrado):
        armazem.ler("s3://minigrid/entradas/nunca-gravado")


def test_uri_de_outro_balde_e_recusada(armazem):
    """Ler de um balde que não é o nosso seria confusão de configuração silenciosa."""
    from minigrid.middleware.blobs import UriInvalida

    with pytest.raises(UriInvalida):
        armazem.ler("s3://outro-balde/entradas/t1")


def test_uri_sem_esquema_s3_e_recusada(armazem):
    from minigrid.middleware.blobs import UriInvalida

    with pytest.raises(UriInvalida):
        armazem.ler("/caminho/local/t1")


def test_blob_grande_atravessa_inteiro(armazem):
    """Uma imagem de verdade tem megabytes; o caminho não pode truncar."""
    conteudo = bytes(range(256)) * 8192  # 2 MiB
    uri = armazem.gravar("entradas/grande", conteudo, "application/octet-stream")
    assert armazem.ler(uri) == conteudo
