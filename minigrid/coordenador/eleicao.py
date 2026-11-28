"""Eleição automática de líder entre as réplicas do coordenador (requisito F).

O enunciado pede duas réplicas com eleição automática em caso de falha. O
mecanismo usado é o lock de sessão do Consul, e vale entender por que ele é
suficiente, porque isso é a substância do requisito:

1. Cada réplica cria uma SESSÃO com TTL e `Behavior=release`.
2. As duas tentam `acquire` na mesma chave. A operação é atômica no Consul:
   no máximo uma sessão detém a chave. Não há "verificar e depois escrever"
   em nenhum lugar deste arquivo — essa sequência seria uma corrida, e duas
   réplicas acabariam líderes ao mesmo tempo.
3. Quem ganha renova a sessão a cada TTL/3 e passa a atender RPC.
4. Quem perde fica em uma CONSULTA BLOQUEANTE sobre a chave. Não é laço de
   polling: o Consul só responde quando algo muda.
5. Quando o líder morre, ele não avisa ninguém — não teria como, se a morte
   foi abrupta. A sessão simplesmente deixa de ser renovada, expira, e o
   Consul libera o lock. A consulta bloqueante do standby retorna, ele
   adquire, e assume.

Duas coisas que não são óbvias e que custaram tempo:

- O líder tem de BATER NO CHECK de saúde do seu registro, não só carregar a
  tag `lider`. Uma verificação TTL no Consul nasce `critical`, e um serviço
  crítico é invisível a `?passing=true`. Um líder eleito e invisível é pior
  que nenhum líder: o lock está tomado, então o standby não assume, e nenhum
  cliente consegue chegar a ninguém.
- Perder a sessão é informação que chega pela RENOVAÇÃO falhando, não por
  evento. Um líder que ignora uma renovação recusada continua se achando
  líder enquanto outro já assumiu — o clássico líder zumbi.
"""

import logging
import threading
from collections.abc import Callable

from minigrid.middleware.consul import ClienteConsul, _segundos_de
from minigrid.middleware.descoberta import NOME_SERVICO_COORDENADOR, TAG_LIDER

registrador = logging.getLogger("minigrid.eleicao")

CHAVE_LIDER = "minigrid/lider"
CHAVE_ENDERECO = "minigrid/lider/endereco"

# Parâmetros da eleição, escolhidos a partir de medição e não de estimativa.
#
# O Consul NÃO invalida uma sessão no TTL exato: ele aplica até o DOBRO do TTL
# como margem de segurança, e só então começa a contar o LockDelay. Medido
# nesta implementação, com TTL de 10s e LockDelay de 5s, o standby assumiu
# após 25,1s.
#
# Daí estes valores: 10s é o mínimo que o Consul aceita de TTL, e 2s de
# LockDelay mantêm a proteção contra dois líderes durante uma partição com
# custo menor. Failover esperado: cerca de 22 segundos para morte abrupta, e
# imediato para desligamento ordenado, que libera o lock em vez de deixá-lo
# expirar.
TTL_PADRAO = "10s"
LOCK_DELAY_PADRAO = "2s"


class Eleicao:
    """Disputa e mantém a liderança de uma réplica do coordenador.

    `ao_assumir` e `ao_perder` são os ganchos por onde o coordenador liga e
    desliga o que só o líder faz: escalonar tarefas e atender RPC. Eles são
    chamados na thread da eleição, então precisam ser rápidos.
    """

    def __init__(
        self,
        consul: ClienteConsul,
        identidade: str,
        endereco: str,
        ttl: str = TTL_PADRAO,
        lock_delay: str = LOCK_DELAY_PADRAO,
    ):
        self._consul = consul
        self.identidade = identidade
        self.endereco = endereco
        self._ttl = ttl
        self._lock_delay = lock_delay

        self._sessao: str | None = None
        self._sou_lider = False
        self._parar = threading.Event()
        self._sem_renovar = threading.Event()
        self._thread: threading.Thread | None = None

        self.ao_assumir: Callable[[], None] = lambda: None
        self.ao_perder: Callable[[], None] = lambda: None

    # -- consulta ----------------------------------------------------------

    def sou_lider(self) -> bool:
        return self._sou_lider

    def endereco_lider(self) -> str | None:
        """Endereço do líder atual, seja ele quem for. Lido do Consul.

        O standby usa isto para responder a quem o chamou por engano, dizendo
        para onde ir. É por isso que a leitura é do KV e não de estado local:
        o standby não sabe quem é o líder, ele consulta.
        """
        valor = self._consul.kv_ler(CHAVE_ENDERECO)
        if isinstance(valor, dict):
            return valor.get("endereco")
        return None

    # -- ciclo de vida -----------------------------------------------------

    def iniciar(self) -> None:
        """Registra o serviço e começa a disputar a liderança em segundo plano."""
        self._registrar(lider=False)
        self._thread = threading.Thread(
            target=self._disputar, name=f"eleicao-{self.identidade}", daemon=True
        )
        self._thread.start()

    def parar(self, esperar_s: float = 15.0) -> None:
        """Desligamento ordenado: libera o lock e se despede do serviço de nomes.

        Liberar explicitamente é o que faz o standby assumir em segundos em vez
        de esperar o TTL inteiro. Só a morte abrupta paga o preço do TTL.

        ESPERA A THREAD MORRER antes de retornar, e isso não é zelo: a thread
        pode estar dentro de uma consulta bloqueante no Consul. Ao voltar dela
        ela re-registra o serviço — e se `parar()` já tivesse retornado e o
        desregistro já tivesse acontecido, o registro RESSUSCITA apontando para
        um servidor gRPC que acabou de fechar. Quem resolvesse o nome depois
        disso abriria canal para um coordenador morto.
        """
        self._parar.set()
        if self._sou_lider:
            self._sou_lider = False
            try:
                self._consul.liberar(CHAVE_LIDER, self._sessao)
            except Exception:  # noqa: BLE001
                pass
            self.ao_perder()
        if self._sessao:
            try:
                self._consul.destruir_sessao(self._sessao)
            except Exception:  # noqa: BLE001
                pass

        # A thread sai no topo do laço ao ver `_parar`; o pior caso é o tempo
        # da consulta bloqueante em curso (2s) mais a folga da requisição.
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=esperar_s)
            if self._thread.is_alive():
                registrador.warning(
                    "a thread de eleição de %s não encerrou em %.0fs; o registro "
                    "pode ressuscitar e apontar para um servidor já fechado",
                    self.identidade,
                    esperar_s,
                )
        # Desregistra DEPOIS da thread morrer: antes, ela poderia re-registrar.
        try:
            self._consul.desregistrar_servico(self.identidade)
        except Exception:  # noqa: BLE001
            pass

    def simular_morte(self) -> None:
        """Para de renovar a sessão e de bater no check, SEM liberar o lock.

        Existe para o teste poder reproduzir morte abrupta. Em produção o que
        causa isso é o processo deixar de existir — e o efeito observável é
        exatamente este.
        """
        self._sem_renovar.set()

    # -- a disputa ---------------------------------------------------------

    def _registrar(self, lider: bool) -> None:
        """(Re)registra o serviço, com ou sem a tag de liderança.

        Os DOIS coordenadores ficam registrados o tempo todo; o que muda na
        eleição é a tag. Registrar só o líder deixaria o painel sem saber que
        existe um standby de pé.
        """
        host, _, porta = self.endereco.rpartition(":")
        self._consul.registrar_servico(
            NOME_SERVICO_COORDENADOR,
            self.identidade,
            {"papel": "lider" if lider else "standby"},
            self._ttl,
            endereco=host or None,
            porta=int(porta) if porta else None,
            tags=[TAG_LIDER] if lider else [],
        )
        self._bater()

    def _bater(self) -> None:
        """Afirma que esta réplica está viva. Sem isto ela é invisível ao cliente."""
        try:
            self._consul.passar_check(f"ttl-{self.identidade}")
        except Exception:  # noqa: BLE001
            pass

    def _assumir(self) -> None:
        self._sou_lider = True
        self._consul.kv_escrever(CHAVE_ENDERECO, {"endereco": self.endereco})
        self._registrar(lider=True)
        self.ao_assumir()

    def _abdicar(self) -> None:
        """Deixa de ser líder sem ter escolhido — a sessão caiu embaixo dele."""
        self._sou_lider = False
        self._sessao = None
        try:
            self._registrar(lider=False)
        except Exception:  # noqa: BLE001
            pass
        self.ao_perder()

    def _disputar(self) -> None:
        intervalo = max(1.0, _segundos_de(self._ttl) / 3)
        indice = 0

        while not self._parar.is_set():
            if self._sem_renovar.is_set():
                # Morte simulada: nada de renovar, nada de bater. A sessão
                # expira e o Consul libera o lock para o outro.
                self._parar.wait(intervalo)
                continue

            try:
                if self._sou_lider:
                    # Renovar é também como se descobre que NÃO se é mais
                    # líder: renovação recusada quer dizer sessão expirada.
                    if self._consul.renovar_sessao(self._sessao):
                        self._bater()
                    else:
                        self._abdicar()
                    self._parar.wait(intervalo)
                    continue

                self._bater()
                if self._sessao is None:
                    self._sessao = self._consul.criar_sessao(self._ttl, self._lock_delay)

                if self._consul.adquirir(CHAVE_LIDER, self._sessao, {"quem": self.identidade}):
                    self._assumir()
                    continue

                # Não conseguiu. Espera a chave mudar em vez de consultar em
                # laço — mas com janela CURTA, e isto não é detalhe de ajuste.
                #
                # Quando o líder morre, o Consul libera o lock e a chave muda,
                # então a consulta retorna. Só que o `LockDelay` ainda está
                # ativo por mais alguns segundos, a aquisição falha, e a
                # próxima consulta bloqueante não tem mais nada para observar:
                # ela esperaria a janela INTEIRA antes de tentar de novo. Com
                # janela de 10s isso somava ~10s desperdiçados ao failover
                # (medido: 33,8s em vez dos ~22s previstos). Com 2s, o atraso
                # extra fica no mesmo patamar do LockDelay.
                indice, _ = self._consul.esperar_mudanca(CHAVE_LIDER, indice, espera="2s")
            except Exception:  # noqa: BLE001
                # Consul momentaneamente inalcançável. Se esta réplica era
                # líder, ela não pode CONTINUAR se achando líder sem conseguir
                # renovar — um líder zumbi faria duas réplicas escalonarem.
                if self._sou_lider:
                    self._abdicar()
                self._sessao = None
                self._parar.wait(intervalo)
