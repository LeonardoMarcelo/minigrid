"""Wrapper de programa legado de linha de comando (requisito A do enunciado).

O enunciado pede um wrapper que integre ao MiniGrid "um programa legado de
linha de comando já existente, tratando-o como um serviço como qualquer outro".
O programa escolhido é o ImageMagick: existe há três décadas, nós não o
escrevemos, não o controlamos e não tocamos nele. Só traduzimos.

O que o wrapper esconde, e por que isso é adaptação de middleware e não um
`subprocess.run` enfeitado:

- A INTERFACE. O ImageMagick fala argumentos de linha de comando, código de
  saída e bytes em `stderr`. O MiniGrid fala dicionário de parâmetros e
  objeto de resultado. O wrapper é a tradução entre os dois vocabulários.
- O NOME DO BINÁRIO. O ImageMagick 7 renomeou `convert` para `magick`, e o 6
  só tem `convert`. O contêiner Debian traz um, o macOS do desenvolvedor traz
  o outro. Quem resolve isso é o wrapper, na inicialização — não o autor da
  tarefa, e não o relatório com uma nota de rodapé.
- O MODO DE FALHAR. Binário ausente vira `ProgramaIndisponivel`, tempo
  estourado vira `TarefaExcedeuTempo` — as mesmas exceções de domínio que uma
  tarefa Python nativa levanta. É isso que faz o cliente não distinguir um
  serviço legado de um nativo.
"""

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from minigrid.tipos import TarefaExcedeuTempo


class ProgramaIndisponivel(Exception):
    """O binário do serviço legado não existe nesta máquina."""


@dataclass(frozen=True)
class ResultadoLegado:
    """O que o programa legado produziu, no vocabulário do MiniGrid."""

    codigo_saida: int
    saida: bytes
    erro: str
    duracao_ms: float


class ServicoLegado:
    """Um programa de linha de comando exposto como serviço do MiniGrid.

    `montar_argv` recebe o dicionário de parâmetros e devolve a lista de
    argumentos. Os argumentos vão como LISTA, nunca por shell: não há
    interpolação, então um nome de arquivo com espaço ou ponto-e-vírgula é só
    um nome de arquivo.
    """

    def __init__(
        self,
        nome: str,
        binario: str,
        montar_argv: Callable[[dict], list[str]],
        alternativas: tuple[str, ...] = (),
    ):
        self.nome = nome
        self._preferido = binario
        self._alternativas = alternativas
        self._montar_argv = montar_argv

    # -- descoberta do binário --------------------------------------------

    def caminho_do_binario(self) -> str | None:
        """Resolve o binário, tentando o preferido e depois as alternativas."""
        for candidato in (self._preferido, *self._alternativas):
            encontrado = candidato if "/" in candidato else shutil.which(candidato)
            if encontrado and os.access(encontrado, os.X_OK):
                return encontrado
        return None

    def disponivel(self) -> bool:
        return self.caminho_do_binario() is not None

    # -- execução ----------------------------------------------------------

    def executar(self, parametros: dict, limite_segundos: int = 60) -> ResultadoLegado:
        """Executa o programa e devolve o resultado traduzido.

        Levanta `ProgramaIndisponivel` se o binário não existe, e
        `TarefaExcedeuTempo` se passar do limite. Código de saída diferente de
        zero NÃO levanta: é informação que o chamador decide o que fazer com,
        e algumas ferramentas usam código de saída como resposta.
        """
        binario = self.caminho_do_binario()
        if binario is None:
            raise ProgramaIndisponivel(
                f"serviço {self.nome!r}: nenhum destes binários existe nesta máquina: "
                f"{(self._preferido, *self._alternativas)}"
            )

        argv = [binario, *self._montar_argv(parametros)]
        inicio = time.perf_counter()
        try:
            processo = subprocess.run(  # noqa: S603 — argv é lista, sem shell
                argv,
                capture_output=True,
                timeout=limite_segundos,
                check=False,
            )
        except subprocess.TimeoutExpired as erro:
            raise TarefaExcedeuTempo(
                f"serviço {self.nome!r} passou de {limite_segundos}s e foi interrompido"
            ) from erro

        return ResultadoLegado(
            codigo_saida=processo.returncode,
            saida=processo.stdout,
            erro=processo.stderr.decode(errors="replace"),
            duracao_ms=(time.perf_counter() - inicio) * 1000,
        )


def _argv_convert(parametros: dict) -> list[str]:
    """Traduz os parâmetros do MiniGrid para a linha de comando do ImageMagick."""
    argv = [parametros["entrada"]]
    if parametros.get("redimensionar"):
        argv += ["-resize", str(parametros["redimensionar"])]
    if parametros.get("qualidade"):
        argv += ["-quality", str(parametros["qualidade"])]
    argv.append(parametros["saida"])
    return argv


# O serviço legado concreto deste projeto.
#
# `magick` primeiro e `convert` como alternativa: o ImageMagick 7 renomeou o
# binário, o 6 não tem o nome novo, e o sistema roda nos dois (Debian no
# contêiner, macOS no desenvolvimento).
SERVICO_IMAGEM_CONVERT = ServicoLegado(
    nome="imagem-convert",
    binario="magick",
    montar_argv=_argv_convert,
    alternativas=("convert",),
)


def registrar_no_catalogo(consul, servico: ServicoLegado) -> None:
    """Anuncia o serviço legado no catálogo, do mesmo jeito que um nativo.

    O catálogo é o que sustenta a afirmação do enunciado de que o programa
    legado é "tratado como um serviço como qualquer outro": ele aparece em
    `minigrid/catalogo/` ao lado de `monte_carlo_pi` e `contar_primos`, com os
    mesmos campos, e o cliente o submete pela mesma chamada `Submeter`.
    """
    consul.kv_escrever(
        f"minigrid/catalogo/{servico.nome}",
        {
            "nome": servico.nome,
            "tipo": "legado",
            "interface": "linha de comando",
            "binario": servico.caminho_do_binario() or servico._preferido,
            "disponivel": servico.disponivel(),
        },
    )
