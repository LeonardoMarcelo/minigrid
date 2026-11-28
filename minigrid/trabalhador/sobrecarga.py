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
"""

import os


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

    def __init__(self, limiar_carga: float = 2.0):
        self.limiar = limiar_carga
        self._cpus = _cpus_do_cgroup()
        self._forcado = False

    def forcar(self, sobrecarregado: bool = True) -> None:
        """Força o veredito. Para o teste e para a demonstração do vídeo.

        Produzir carga real de propósito, na hora da gravação, seria lento e
        imprevisível; este gancho faz a cena acontecer quando o roteiro pede.
        O caminho de produção é o `carga_por_cpu` abaixo.
        """
        self._forcado = sobrecarregado

    def carga_por_cpu(self) -> float:
        try:
            return os.getloadavg()[0] / self._cpus
        except (OSError, AttributeError):
            return 0.0

    def sobrecarregado(self) -> bool:
        return self._forcado or self.carga_por_cpu() > self.limiar
