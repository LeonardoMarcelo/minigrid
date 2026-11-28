"""Registro de trabalhadores e descoberta de nomes (requisito F).

Duas direções, e elas são assimétricas de propósito:

PARA DENTRO — um trabalhador que inicia se anuncia. E só isso: ele não escuta
porta nenhuma, não tem endereço, e ninguém o chama. O registro serve para o
painel mostrá-lo e para o coordenador saber que ele existe. Essa ausência de
endereço não é economia de código, é a transparência de localização levada ao
limite: não há endereço para o cliente conhecer.

PARA FORA — o cliente precisa achar o coordenador líder. Ele consulta por NOME
e TAG, nunca por endereço configurado. É o que permite o líder trocar de
máquina no meio de uma sessão de uso sem ninguém reconfigurar nada.
"""

import os
import platform
import threading

from minigrid.middleware.consul import ClienteConsul
from minigrid.tipos import ResolucaoFalhou

TTL_PADRAO = "15s"
INTERVALO_BATIDA_S = 5.0
NOME_SERVICO_TRABALHADOR = "trabalhador"
NOME_SERVICO_COORDENADOR = "coordenador"
TAG_LIDER = "lider"


def identidade_local() -> dict:
    """Descreve este processo para o serviço de nomes.

    `platform.machine()` é a prova de heterogeneidade do requisito D: devolve
    `x86_64` na EC2-A e `aarch64` na EC2-B, sem emulação no meio. Este valor
    viaja em cada evento de tarefa, então a arquitetura de quem executou
    aparece no painel e no log — é assim que o vídeo mostra o nó ARM
    trabalhando.
    """
    arquitetura = platform.machine()
    return {
        "id": f"{NOME_SERVICO_TRABALHADOR}-{platform.node()}-{arquitetura}",
        "arquitetura": arquitetura,
        "ambiente": "conteiner",
        "runtimes": os.environ.get("RUNTIMES", "python,legado").split(","),
        "cpus": os.cpu_count() or 1,
        "memoria_mb": _memoria_mb(),
    }


def _memoria_mb() -> int:
    """Memória disponível ao processo, em MB.

    Lê o limite do cgroup quando existe, e não a memória da máquina: dentro de
    um contêiner com `memory: 512M`, o que interessa é o teto do cgroup. Ler a
    memória do host faria o trabalhador anunciar uma capacidade que ele não
    tem.
    """
    for caminho in (
        "/sys/fs/cgroup/memory.max",  # cgroups v2
        "/sys/fs/cgroup/memory/memory.limit_in_bytes",  # cgroups v1
    ):
        try:
            with open(caminho) as arquivo:
                bruto = arquivo.read().strip()
            if bruto and bruto != "max":
                limite = int(bruto)
                # Valor absurdo significa "sem limite" em cgroups v1.
                if limite < (1 << 50):
                    return limite // (1024 * 1024)
        except (OSError, ValueError):
            continue

    try:
        return (os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) // (1024 * 1024)
    except (OSError, ValueError, AttributeError):
        return 0


class RegistroTrabalhador:
    """Mantém este trabalhador anunciado no serviço de nomes enquanto ele vive.

    A thread de batida é `daemon` de propósito: se o processo principal morrer
    de forma abrupta, ela morre com ele, as batidas param, e o Consul remove o
    serviço pelo TTL. Uma thread não-daemon manteria o processo meio-vivo e o
    trabalhador apareceria saudável sem estar — exatamente o estado que mais
    atrapalha um sistema distribuído.
    """

    def __init__(
        self, consul: ClienteConsul, id_trabalhador: str, meta: dict, ttl: str = TTL_PADRAO
    ):
        self._consul = consul
        self.id = id_trabalhador
        self._meta = meta
        self._ttl = ttl
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def id_check(self) -> str:
        return f"ttl-{self.id}"

    def entrar(self) -> None:
        """Registra e começa a bater. Chamado ao subir."""
        self._consul.registrar_servico(NOME_SERVICO_TRABALHADOR, self.id, self._meta, self._ttl)
        self._consul.passar_check(self.id_check)

        self._thread = threading.Thread(
            target=self._bater_ate_parar, name=f"batida-{self.id}", daemon=True
        )
        self._thread.start()

    def _bater_ate_parar(self) -> None:
        while not self._parar.wait(self._intervalo()):
            try:
                self._consul.passar_check(self.id_check)
            except Exception:  # noqa: BLE001
                # Falha de rede momentânea não derruba o trabalhador: o TTL dá
                # margem para várias batidas perdidas antes de marcar crítico.
                pass

    def _intervalo(self) -> float:
        """Bate com folga confortável dentro do TTL.

        Um terço do TTL: duas batidas podem se perder e o nó continua saudável.
        Bater exatamente no TTL faria qualquer atraso de rede virar falso
        positivo de morte.
        """
        from minigrid.middleware.consul import _segundos_de

        return min(INTERVALO_BATIDA_S, max(0.5, _segundos_de(self._ttl) / 3))

    def parar_batidas(self) -> None:
        """Para de afirmar que está vivo, SEM desregistrar.

        Existe para o teste poder simular morte abrupta. Em produção o que
        causa isso é o processo deixar de existir.
        """
        self._parar.set()

    def sair(self) -> None:
        """Desligamento ordenado: para de bater e se despede do serviço de nomes."""
        self.parar_batidas()
        try:
            self._consul.desregistrar_servico(self.id)
        except Exception:  # noqa: BLE001 — encerrando de qualquer forma
            pass


def resolver_lider(consul: ClienteConsul) -> str:
    """Devolve `host:porta` do coordenador líder.

    Consulta por nome de serviço e tag, não por endereço. Os dois
    coordenadores estão registrados; só o que detém o lock carrega a tag
    `lider`. Levanta `ResolucaoFalhou` quando não há líder — durante a janela
    de eleição, por exemplo — e quem trata isso é a fachada do cliente, com
    nova tentativa.
    """
    instancias = consul.servicos_saudaveis(NOME_SERVICO_COORDENADOR, tag=TAG_LIDER)
    if not instancias:
        raise ResolucaoFalhou(
            "nenhum coordenador está registrado como líder no serviço de nomes; "
            "pode ser a janela de eleição, ou nenhuma réplica está de pé"
        )

    servico = instancias[0]["Service"]
    # `Address` do serviço vazio significa "use o endereço do nó", que é a
    # convenção do Consul quando o serviço não declara um próprio.
    endereco = servico.get("Address") or instancias[0]["Node"]["Address"]
    return f"{endereco}:{servico['Port']}"
