"""Conversão de um lote de imagens pelo programa legado, com checkpoint.

É a tarefa onde três requisitos se encontram em um lugar só:

- requisito A, porque o trabalho é feito pelo ImageMagick através do wrapper,
  e não por código nosso;
- requisito E, porque o lote é checkpointável por arquivo;
- e o caso concreto de "quais recursos locais precisam ser reestabelecidos no
  destino", porque o arquivo meio-escrito que o trabalhador morto deixou atrás
  é lixo que o trabalhador de destino tem de descartar.

O checkpoint guarda a lista de arquivos CONFIRMADOS, nunca o que estava em
andamento. É a diferença entre retomar e corromper: um arquivo cujo
`magick` foi interrompido no meio existe em disco, tem tamanho maior que zero,
e está incompleto. Ele não entra em `feitos`, então é refeito do início.
"""

import pathlib

from minigrid.middleware.wrapper_cli import SERVICO_IMAGEM_CONVERT

SUBPASTA_SAIDA = "saida"


def executar(entrada: dict, estado: dict | None, salvar) -> dict:
    arquivos = list(entrada.get("arquivos", []))

    # `pasta` vem de dois lugares, e os dois são legítimos:
    #
    #   - informada diretamente, quando as imagens já estão no nó (teste, uso
    #     local);
    #   - preenchida pelo TRABALHADOR, que a criou ao rebaixar a entrada do
    #     armazém por URI. É este o caminho de produção, e é ele que permite
    #     a tarefa migrar entre hosts: o nó de destino não herda arquivo
    #     nenhum, ele baixa de novo.
    #
    # A tarefa não conhece o armazém, de propósito: ela recebe um caminho
    # local e trabalha. Quem resolve a origem é o middleware.
    pasta = pathlib.Path(entrada["pasta"])
    redimensionar = entrada.get("redimensionar", "50%")

    destino = pasta / SUBPASTA_SAIDA
    destino.mkdir(parents=True, exist_ok=True)

    feitos = list((estado or {}).get("feitos", []))
    total = max(1, len(arquivos))

    for nome in arquivos:
        if nome in feitos:
            continue

        saida = destino / nome
        # Descarta resíduo de uma execução interrompida. O arquivo pode existir
        # e estar incompleto — foi por isso que ele não entrou em `feitos`.
        if saida.exists():
            saida.unlink()

        resultado = SERVICO_IMAGEM_CONVERT.executar(
            {
                "entrada": str(pasta / nome),
                "saida": str(saida),
                "redimensionar": redimensionar,
            }
        )
        if resultado.codigo_saida != 0:
            raise RuntimeError(f"conversão de {nome!r} falhou: {resultado.erro.strip()}")

        feitos.append(nome)
        # Só depois de o programa legado ter terminado com código zero o nome
        # entra no checkpoint. Salvar antes transformaria uma interrupção em
        # arquivo corrompido que o sistema consideraria pronto.
        salvar({"feitos": feitos}, f"{len(feitos) / total:.2f}")

    return {
        "convertidos": len(feitos),
        "arquivos": feitos,
        "pasta_saida": str(destino),
    }
