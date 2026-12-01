"""Tipos do domínio do MiniGrid.

Este módulo não conhece gRPC, AMQP, Consul nem Docker. É o vocabulário comum
que as três camadas usam para conversar, e por isso vive na base de tudo.

A peça mais importante daqui é `validar_neutro`. Ela é o que transforma a
promessa de migração entre arquiteturas heterogêneas (requisito E do enunciado)
em algo verificado por código em vez de combinado por convenção.
"""

from dataclasses import dataclass, field, fields
from enum import Enum, StrEnum


class Estado(StrEnum):
    """Os cinco estados que o enunciado exige, com estes literais exatos.

    A ordem da declaração é a ordem do ciclo de vida, e o enum do protobuf
    espelha esta lista — há teste comparando os dois conjuntos.
    """

    RECEBIDA = "recebida"
    EM_EXECUCAO = "em_execucao"
    CONCLUIDA = "concluida"
    MIGRADA = "migrada"
    FALHOU = "falhou"


class Runtime(StrEnum):
    """Em que ambiente de execução a tarefa precisa rodar.

    `LEGADO` é o programa de linha de comando encapsulado pelo wrapper. Ele
    aparece aqui como par dos outros dois de propósito: para o middleware, um
    binário de terceiros é um runtime como qualquer outro.
    """

    PYTHON = "python"
    JVM = "jvm"
    LEGADO = "legado"


class Afinidade(StrEnum):
    """Exigência de arquitetura de processador.

    `QUALQUER` é o caso normal e o que exercita a transparência: o cliente não
    escolhe máquina. As outras duas existem para poder forçar uma tarefa a um
    nó específico — útil na demonstração e nos testes de migração cruzada.
    """

    QUALQUER = "qualquer"
    AMD64 = "amd64"
    ARM64 = "arm64"


class CheckpointNaoNeutro(Exception):
    """Estado de checkpoint com dado que não atravessa troca de arquitetura."""


class TarefaFalhou(Exception):
    """O código da tarefa falhou. Reentregar não resolve."""


class TarefaExcedeuTempo(TarefaFalhou):
    """A tarefa passou do limite de tempo e foi interrompida."""


class PedidoDeMigracao(Exception):
    """A tarefa deve voltar à fila com o checkpoint atual. NÃO é falha.

    Mora aqui, e não no trabalhador, por uma razão que custou seis testes: ela
    é levantada DENTRO do `salvar` que a tarefa chama, atravessa o quadro da
    tarefa, e passa pelo executor no caminho de volta. O executor converte
    qualquer exceção desconhecida em `TarefaFalhou` — então o pedido de
    migração chegava ao trabalhador disfarçado de falha, e o gatilho de
    sobrecarga do requisito E simplesmente não funcionava. Para o executor
    poder deixá-la passar, ele precisa conhecê-la, e para isso ela tem de
    viver na base.
    """


class ResolucaoFalhou(Exception):
    """Não foi possível resolver um nome no serviço de nomes.

    O cliente nunca vê um erro de gRPC cru: o middleware converte falha de
    transporte e de liderança nesta exceção, depois de esgotar as tentativas.
    """


class FalhaDePublicacao(Exception):
    """O broker não confirmou a publicação. A tarefa não foi aceita."""


# Tipos que atravessam com segurança uma troca de arquitetura de processador.
# `float` está fora de propósito: sua representação é binária, e o ponto de
# todo o checkpoint é não depender de representação. Número fracionário entra
# como string decimal. `tuple` também está fora, mas por outro motivo — JSON
# não tem tupla, então uma tupla salva voltaria como lista, e o checkpoint
# deixaria de valer a identidade "o que eu salvei é o que eu carrego".
_ESCALARES_NEUTROS = (str, bool, int)

# A faixa de `long` com sinal da JVM. É o teto real da neutralidade de
# inteiros, e não o de Python, porque o checkpoint tem de ser legível pelos
# DOIS runtimes — a promessa é simétrica ou não é promessa.
_MAXIMO_64_BITS = 2**63 - 1
_MINIMO_64_BITS = -(2**63)


def validar_neutro(estado, _caminho: str = "estado") -> None:
    """Levanta `CheckpointNaoNeutro` se `estado` tiver algo dependente de arquitetura.

    Percorre a estrutura inteira em profundidade. A mensagem de erro nomeia o
    caminho exato do valor ofensor, porque quem escreve uma tarefa precisa saber
    qual campo corrigir, não que "o checkpoint é inválido".
    """
    if estado is None:
        return

    if isinstance(estado, dict):
        for chave, valor in estado.items():
            if not isinstance(chave, str):
                raise CheckpointNaoNeutro(
                    f"{_caminho}: chave de tipo {type(chave).__name__}. "
                    "Chave de checkpoint tem de ser string — JSON não tem outro tipo de chave."
                )
            validar_neutro(valor, f"{_caminho}.{chave}")
        return

    if isinstance(estado, list):
        for indice, valor in enumerate(estado):
            validar_neutro(valor, f"{_caminho}[{indice}]")
        return

    # bool antes de int não é necessário aqui porque ambos são aceitos, mas a
    # ordem importa para a mensagem: `isinstance(1.5, int)` é falso, então
    # float cai no `raise` abaixo, que é exatamente o que se quer.
    if isinstance(estado, _ESCALARES_NEUTROS):
        # `int` em Python tem precisão arbitrária; `long` na JVM não. Um valor
        # fora da faixa de 64 bits com sinal passava daqui, era gravado como
        # checkpoint "neutro", e MATAVA a tarefa ao ser retomada num nó JVM: o
        # Jackson devolve `BigInteger` acima de 2^63, e a validação do lado
        # Java recusa — com a mensagem culpando o checkpoint, não quem o
        # escreveu. Era o furo mais sutil da neutralidade, e só aparecia na
        # migração entre runtimes, que é justamente a demonstração mais forte
        # do projeto.
        if isinstance(estado, int) and not isinstance(estado, bool):
            if not (_MINIMO_64_BITS <= estado <= _MAXIMO_64_BITS):
                raise CheckpointNaoNeutro(
                    f"{_caminho}: inteiro fora da faixa de 64 bits com sinal "
                    f"({_MINIMO_64_BITS} a {_MAXIMO_64_BITS}). Em Python ele é "
                    "representável, mas o outro lado da migração é a JVM, onde "
                    "`long` tem 64 bits — o checkpoint não atravessaria. "
                    f"Guarde como string decimal. Valor recebido: {estado!r}"
                )
        return

    if isinstance(estado, float):
        raise CheckpointNaoNeutro(
            f"{_caminho}: float não é neutro de arquitetura — sua representação é binária. "
            f"Guarde como string decimal, por exemplo f'{{valor:.6f}}'. Valor recebido: {estado!r}"
        )

    if isinstance(estado, tuple):
        raise CheckpointNaoNeutro(
            f"{_caminho}: tuple não sobrevive à ida e volta em JSON — voltaria como list. "
            "Use list para o checkpoint carregar o mesmo tipo que salvou."
        )

    raise CheckpointNaoNeutro(
        f"{_caminho}: tipo {type(estado).__name__} não atravessa troca de arquitetura. "
        "Em checkpoint só entram str, int, bool, None, list e dict."
    )


class _Serializavel:
    """Ida e volta em JSON para as dataclasses do domínio.

    Mixin em vez de repetir `para_json`/`de_json` em cinco classes. A conversão
    de enum e de tupla é derivada das anotações de tipo da própria dataclass, o
    que faz um campo novo funcionar sem tocar neste código.
    """

    def para_json(self) -> dict:
        saida = {}
        for campo in fields(self):
            valor = getattr(self, campo.name)
            if isinstance(valor, Enum):
                saida[campo.name] = valor.value
            elif isinstance(valor, tuple):
                saida[campo.name] = list(valor)
            else:
                saida[campo.name] = valor
        return saida

    @classmethod
    def de_json(cls, dados: dict):
        argumentos = {}
        for campo in fields(cls):
            if campo.name not in dados:
                continue
            valor = dados[campo.name]
            tipo = campo.type
            if isinstance(tipo, type) and issubclass(tipo, Enum):
                valor = tipo(valor)
            elif getattr(tipo, "__origin__", None) is tuple:
                valor = tuple(valor)
            argumentos[campo.name] = valor
        return cls(**argumentos)


@dataclass(frozen=True)
class Tarefa(_Serializavel):
    """O que a aplicação cliente monta e entrega ao middleware.

    Note o que não está aqui: endereço de coordenador, endereço de trabalhador,
    quantidade de nós. É essa ausência que dá a transparência de localização.
    """

    runtime: Runtime
    codigo: str
    ponto_de_entrada: str = "executar"
    entrada: dict = field(default_factory=dict)
    afinidade: Afinidade = Afinidade.QUALQUER


@dataclass(frozen=True)
class DescritorTarefa(_Serializavel):
    """A `Tarefa` depois de aceita: ganhou identidade e viaja na fila.

    Carrega o código junto com os dados — é isso que caracteriza a mobilidade
    fraca que o enunciado pede. `tentativas` cresce a cada reentrega e é o que
    permite distinguir migração legítima de laço infinito.
    """

    id_tarefa: str
    runtime: Runtime
    afinidade: Afinidade
    codigo: str
    ponto_de_entrada: str
    entrada: dict
    tentativas: int = 0


@dataclass(frozen=True)
class Checkpoint(_Serializavel):
    """O último ponto de verificação de uma tarefa em andamento.

    `estado` é opaco ao middleware: quem define o conteúdo é a tarefa. O
    middleware só garante, por `validar_neutro`, que o que entra ali atravessa
    uma troca de arquitetura.

    `progresso` é string decimal de duas casas ("0.00" a "1.00"), não float.
    Formato fixo porque assim a comparação lexicográfica é correta, e string
    porque o checkpoint inteiro tem de ser neutro.
    """

    estado: dict
    progresso: str
    instante: str
    trabalhador: str
    arquitetura: str


@dataclass(frozen=True)
class Evento(_Serializavel):
    """Mudança de estado divulgada em publicação/assinatura.

    Aqui `progresso` é float, ao contrário do `Checkpoint`: este objeto existe
    para exibição no painel e no cliente, não para atravessar arquitetura.
    """

    id_tarefa: str
    estado: Estado
    instante: str
    progresso: float = 0.0
    trabalhador: str = ""
    arquitetura: str = ""
    detalhe: str = ""


@dataclass(frozen=True)
class InfoTrabalhador(_Serializavel):
    """O que o serviço de nomes sabe sobre um trabalhador.

    Espelha campo a campo a mensagem protobuf `minigrid.Trabalhador`, porque a
    fachada do middleware converte uma na outra. `runtimes` é tupla porque a
    dataclass é congelada.
    """

    id: str
    arquitetura: str
    ambiente: str
    runtimes: tuple[str, ...]
    situacao: str
