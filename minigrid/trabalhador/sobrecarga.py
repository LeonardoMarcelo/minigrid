"""Detector de sobrecarga — o terceiro gatilho de migração (requisito E).

O enunciado pede que o sistema migre uma tarefa "quando o nó original for
sobrecarregado ou desligado". Desligamento é evento; sobrecarga é condição, e
precisa ser observada.

A observação é a carga média por CPU. Dentro de um contêiner isso tem uma
armadilha: `os.getloadavg()` devolve a carga do HOST, não do contêiner — o
cgroup limita quanto de CPU o processo recebe, mas não isola a métrica. Então o
divisor usado é o número de CPUs que o cgroup permite, não `os.cpu_count()`.
Sem isso, um contêiner com 0,5 CPU em um host de 8 núcleos nunca se
consideraria sobrecarregado.

Há uma JANELA DE ESPERA entre pedidos de migração, e ela não é um detalhe de
afinação: sem ela o gatilho vira laço. Medido na AWS, 8532 entregas da mesma
mensagem numa fila com 3 publicações — o nó devolvia a tarefa por sobrecarga,
era o único consumidor apto, pegava de volta em 90ms, continuava sobrecarregado
porque nada havia mudado, e devolvia outra vez. O nó queimava CPU em ida e
volta de checkpoint em vez de executar, o que alimentava a própria carga alta.

Devolver trabalho só ajuda se houver OUTRO nó para pegá-lo, e o trabalhador
não tem como saber se há. A defesa possível é temporal: pedir no máximo uma
vez por janela. Se ninguém assumiu naquele intervalo, executar aqui — mesmo
saturado — é melhor que ricochetear a tarefa indefinidamente.
"""

import os
import time
from collections.abc import Callable


def _cpus_do_cgroup() -> float:
    """Quantas CPUs este processo pode usar, segundo o cgroup.

    Em cgroups v2 o arquivo tem a forma "<quota> <periodo>", e a razão entre os
    dois é a fração de CPU permitida. `max` significa sem limite, e aí o que
    vale é a contagem de CPUs da máquina.
    """
    try:
        with open("/sys/fs/cgroup/cpu.max") as arquivo:
            quota, periodo = arquivo.read().split()
        if quota != "max":
            return max(0.1, int(quota) / int(periodo))
    except (OSError, ValueError):
        pass

    try:  # cgroups v1
        with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") as arquivo:
            quota = int(arquivo.read().strip())
        with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as arquivo:
            periodo = int(arquivo.read().strip())
        if quota > 0:
            return max(0.1, quota / periodo)
    except (OSError, ValueError):
        pass

    return float(os.cpu_count() or 1)


class DetectorSobrecarga:
    """Diz se este nó está sobrecarregado o bastante para devolver trabalho.

    `limiar_carga` é carga POR CPU permitida. 2.0 significa "há duas vezes
    mais trabalho pronto do que CPU para executá-lo" — um nó nesse estado
    entrega a tarefa mais devagar do que outro nó ocioso entregaria, e é esse
    o critério que justifica migrar.
    """

    def __init__(
        self,
        limiar_carga: float = 2.0,
        espera_entre_pedidos: float = 60.0,
        relogio: Callable[[], float] = time.monotonic,
    ):
        self.limiar = limiar_carga
        self.espera = espera_entre_pedidos
        self._relogio = relogio
        self._cpus = _cpus_do_cgroup()
        self._forcado = False
        self._ultimo_pedido: float | None = None

    def forcar(self, sobrecarregado: bool = True) -> None:
        """Força o veredito. Para o teste e para a demonstração do vídeo.

        Produzir carga real de propósito, na hora da gravação, seria lento e
        imprevisível; este gancho faz a cena acontecer quando o roteiro pede.
        O caminho de produção é o `carga_por_cpu` abaixo.

        Ele IGNORA a janela de espera de propósito: é um gancho de encenação,
        e quem o liga quer o veredito agora. Carga real passa pela janela.
        """
        self._forcado = sobrecarregado

    def carga_por_cpu(self) -> float:
        try:
            return os.getloadavg()[0] / self._cpus
        except (OSError, AttributeError):
            return 0.0

    def sobrecarregado(self) -> bool:
        """Responde "devo passar esta tarefa adiante AGORA?".

        É uma decisão, não uma observação pura: responder "sim" abre a janela
        de espera. A assimetria é deliberada, e o motivo foi medido em
        produção — ver o comentário da janela acima.
        """
        if self._forcado:
            return True
        if self.carga_por_cpu() <= self.limiar:
            return False

        agora = self._relogio()
        if self._ultimo_pedido is not None and agora - self._ultimo_pedido < self.espera:
            return False
        self._ultimo_pedido = agora
        return True
