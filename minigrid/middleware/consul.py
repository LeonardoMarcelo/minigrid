"""Cliente do Consul — serviço de nomes e coordenação (requisito F).

Fala a API HTTP diretamente, em vez de usar uma biblioteca de Consul. Três
motivos: a API é simples, uma dependência menos, e o relatório pode classificar
este fluxo honestamente como HTTP/REST, que é o que ele é.

Este arquivo cresce em duas etapas. Aqui está o armazém de chave e valor, que é
onde vivem o estado das tarefas e os checkpoints. O registro de serviços, as
sessões e o lock de liderança entram na Tarefa 7, na mesma classe.
"""

import base64
import json
from typing import Any

from minigrid.middleware.transporte import sessao_http


class FalhaNoConsul(Exception):
    """O Consul respondeu algo que não dá para interpretar."""


class ClienteConsul:
    """Acesso ao Consul por HTTP.

    A estrutura de chaves usada pelo sistema inteiro, que vai literal para o
    relatório:

        minigrid/lider                     lock de liderança
        minigrid/lider/endereco            endereço do coordenador líder
        minigrid/tarefas/<id>/estado       um dos cinco estados do enunciado
        minigrid/tarefas/<id>/metadados    submissão, trabalhador, tentativas
        minigrid/checkpoints/<id>          ponto de verificação, JSON opaco
        minigrid/catalogo/<servico>        serviços oferecidos, nativos e legado
    """

    def __init__(self, endereco: str, timeout_s: float = 5.0):
        # Aceita "host:porta" e também URL completa, porque o .env de um host
        # e o de outro não precisam concordar no formato.
        self.base = endereco if endereco.startswith("http") else f"http://{endereco}"
        self._http = sessao_http(timeout_s)

    # -- chave e valor -----------------------------------------------------

    def kv_escrever(self, chave: str, valor: Any) -> None:
        """Grava `valor` serializado em JSON."""
        self.kv_escrever_cru(chave, json.dumps(valor, ensure_ascii=False))

    def kv_escrever_cru(self, chave: str, texto: str) -> None:
        """Grava texto sem serializar.

        Existe para o teste poder plantar JSON inválido e provar que a leitura
        tolera corrupção em vez de estourar. Não é usado em produção.
        """
        resposta = self._http.put(f"{self.base}/v1/kv/{chave}", data=texto.encode())
        if not resposta.ok:
            raise FalhaNoConsul(
                f"escrita em {chave!r} falhou: {resposta.status_code} {resposta.text}"
            )

    def kv_ler(self, chave: str) -> Any | None:
        """Devolve o valor desserializado, ou `None` se a chave não existe.

        Devolve `None` TAMBÉM quando o conteúdo não é JSON válido. Isso é
        deliberado e não é engolir erro: o único consumidor que pode encontrar
        valor corrompido é o carregamento de checkpoint, e para ele "não há
        checkpoint" é um estado tratado — a tarefa recomeça. Estourar aqui
        mataria o trabalhador em laço.
        """
        resposta = self._http.get(f"{self.base}/v1/kv/{chave}")
        if resposta.status_code == 404:
            return None
        if not resposta.ok:
            raise FalhaNoConsul(f"leitura de {chave!r} falhou: {resposta.status_code}")
        itens = resposta.json()
        if not itens:
            return None
        bruto = itens[0].get("Value")
        if bruto is None:
            return None
        try:
            return json.loads(base64.b64decode(bruto))
        except (ValueError, TypeError):
            return None

    def kv_remover(self, chave: str, recursivo: bool = False) -> None:
        parametros = {"recurse": "true"} if recursivo else None
        self._http.delete(f"{self.base}/v1/kv/{chave}", params=parametros)

    def kv_listar(self, prefixo: str) -> list[str]:
        """Lista as chaves sob `prefixo`. Lista vazia se não houver nenhuma."""
        resposta = self._http.get(f"{self.base}/v1/kv/{prefixo}", params={"keys": "true"})
        if resposta.status_code == 404:
            return []
        if not resposta.ok:
            raise FalhaNoConsul(f"listagem de {prefixo!r} falhou: {resposta.status_code}")
        return resposta.json()

    # -- registro de serviços ---------------------------------------------

    def registrar_servico(
        self,
        nome: str,
        id_servico: str,
        meta: dict,
        ttl: str,
        endereco: str | None = None,
        porta: int | None = None,
        tags: list[str] | None = None,
    ) -> None:
        """Registra o serviço com uma verificação de saúde por TTL.

        A verificação TTL é o coração da detecção de falha deste sistema: o
        serviço afirma estar vivo periodicamente, e quando para de afirmar o
        Consul o marca crítico e depois o remove. Ninguém precisa descobrir
        que um nó morreu — o silêncio dele é a descoberta.

        `DeregisterCriticalServiceAfter` tem de ser maior que o TTL, senão o
        Consul recusa o registro. Ver a Nota abaixo sobre o mínimo de 1 minuto.

        Valores de `Meta` no Consul são obrigatoriamente string. Converter aqui,
        na fronteira, poupa cada chamador de lembrar disso — e lista vira
        texto separado por vírgula, que é o que `ListarTrabalhadores` desfaz.
        """
        corpo: dict[str, Any] = {
            "Name": nome,
            "ID": id_servico,
            "Meta": {k: _como_texto(v) for k, v in meta.items()},
            "Check": {
                "CheckID": f"ttl-{id_servico}",
                "Name": f"vida de {id_servico}",
                "TTL": ttl,
                # O Consul impõe mínimo de 1 minuto neste campo. Usar o TTL
                # aqui faria o registro ser recusado para TTL curto, que é
                # justamente o que o teste de morte abrupta precisa.
                "DeregisterCriticalServiceAfter": "1m",
            },
        }
        if endereco:
            corpo["Address"] = endereco
        if porta:
            corpo["Port"] = porta
        if tags:
            corpo["Tags"] = tags

        resposta = self._http.put(f"{self.base}/v1/agent/service/register", json=corpo)
        if not resposta.ok:
            raise FalhaNoConsul(
                f"registro de {id_servico!r} falhou: {resposta.status_code} {resposta.text}"
            )

    def passar_check(self, id_check: str) -> None:
        """Afirma que o serviço está vivo. É a batida do coração."""
        self._http.put(f"{self.base}/v1/agent/check/pass/{id_check}")

    def desregistrar_servico(self, id_servico: str) -> None:
        """Remove o serviço na hora, sem esperar TTL. Desligamento ordenado."""
        self._http.put(f"{self.base}/v1/agent/service/deregister/{id_servico}")

    def servicos_saudaveis(self, nome: str, tag: str | None = None) -> list[dict]:
        """Instâncias do serviço que estão passando na verificação de saúde.

        `passing` não é opcional: sem ele a consulta devolveria também os nós
        críticos, e o cliente abriria canal para um coordenador morto.
        """
        parametros: dict[str, Any] = {"passing": "true"}
        if tag:
            parametros["tag"] = tag
        resposta = self._http.get(f"{self.base}/v1/health/service/{nome}", params=parametros)
        if not resposta.ok:
            raise FalhaNoConsul(f"consulta de {nome!r} falhou: {resposta.status_code}")
        return resposta.json()

    # -- sessões e lock (a base da eleição da Tarefa 8) -------------------

    def criar_sessao(self, ttl: str, lock_delay: str) -> str:
        """Cria uma sessão e devolve seu identificador.

        `Behavior=release` é o que transforma uma sessão expirada em lock
        liberado, em vez de chave apagada. Com `delete`, o líder morto levaria
        o valor embora e o standby não teria o que ler.

        `LockDelay` é a janela em que o Consul recusa nova aquisição depois de
        uma perda de sessão involuntária. Protege contra dois líderes num
        momento de partição — custa até 5 s a mais no failover, e vale.
        """
        corpo = {"TTL": ttl, "Behavior": "release", "LockDelay": lock_delay}
        resposta = self._http.put(f"{self.base}/v1/session/create", json=corpo)
        if not resposta.ok:
            raise FalhaNoConsul(f"criação de sessão falhou: {resposta.status_code} {resposta.text}")
        return resposta.json()["ID"]

    def renovar_sessao(self, id_sessao: str) -> bool:
        """Renova a sessão. Devolve se ela ainda existia.

        `False` significa que a sessão já expirou — e para o coordenador isso
        quer dizer "eu não sou mais o líder, mesmo que eu ache que sou". É o
        sinal mais importante que um líder pode receber.
        """
        resposta = self._http.put(f"{self.base}/v1/session/renew/{id_sessao}")
        return resposta.ok

    def destruir_sessao(self, id_sessao: str) -> None:
        self._http.put(f"{self.base}/v1/session/destroy/{id_sessao}")

    def sessoes(self) -> list[dict]:
        """Lista as sessões ativas. Usado pelos testes para isolar execuções."""
        resposta = self._http.get(f"{self.base}/v1/session/list")
        return resposta.json() if resposta.ok else []

    def servicos_do_agente(self) -> dict:
        """Todos os serviços registrados neste agente, saudáveis ou não.

        `servicos_saudaveis` filtra por `passing`; este devolve o registro
        bruto. Usado pelos testes para limpar resíduo entre execuções.
        """
        resposta = self._http.get(f"{self.base}/v1/agent/services")
        return resposta.json() if resposta.ok else {}

    def adquirir(self, chave: str, id_sessao: str, valor: Any) -> bool:
        """Tenta tomar o lock. Devolve se conseguiu.

        É uma operação atômica do Consul: no máximo uma sessão detém a chave.
        Não há aqui "verificar e depois escrever" — essa sequência seria uma
        corrida, e duas réplicas acabariam líderes ao mesmo tempo.
        """
        resposta = self._http.put(
            f"{self.base}/v1/kv/{chave}",
            params={"acquire": id_sessao},
            data=json.dumps(valor, ensure_ascii=False).encode(),
        )
        if not resposta.ok:
            raise FalhaNoConsul(f"aquisição de {chave!r} falhou: {resposta.status_code}")
        return resposta.json() is True

    def liberar(self, chave: str, id_sessao: str) -> None:
        """Devolve o lock voluntariamente. Desligamento ordenado do líder."""
        self._http.put(f"{self.base}/v1/kv/{chave}", params={"release": id_sessao})

    def esperar_mudanca(
        self, chave: str, indice: int, espera: str = "10s"
    ) -> tuple[int, Any | None]:
        """Consulta bloqueante: espera a chave mudar. Devolve `(indice, valor)`.

        É o que permite o standby reagir à liberação do lock em menos de um
        segundo, em vez de consultar em laço. O timeout tem de ser maior que
        `espera`, senão a sessão HTTP aborta antes do Consul responder.
        """
        segundos = _segundos_de(espera)
        resposta = self._http.get(
            f"{self.base}/v1/kv/{chave}",
            params={"index": indice, "wait": espera},
            timeout=segundos + 5,
        )
        novo_indice = int(resposta.headers.get("X-Consul-Index", indice))
        if resposta.status_code == 404:
            return novo_indice, None
        if not resposta.ok:
            raise FalhaNoConsul(f"espera em {chave!r} falhou: {resposta.status_code}")
        itens = resposta.json()
        if not itens or itens[0].get("Value") is None:
            return novo_indice, None
        try:
            return novo_indice, json.loads(base64.b64decode(itens[0]["Value"]))
        except (ValueError, TypeError):
            return novo_indice, None


def _como_texto(valor: Any) -> str:
    """Converte um valor de metadado para o texto que o Consul aceita."""
    if isinstance(valor, (list, tuple)):
        return ",".join(str(item) for item in valor)
    return str(valor)


def _segundos_de(espera: str) -> float:
    """Converte "10s" ou "2m" em segundos."""
    if espera.endswith("ms"):
        return float(espera[:-2]) / 1000
    if espera.endswith("s"):
        return float(espera[:-1])
    if espera.endswith("m"):
        return float(espera[:-1]) * 60
    return float(espera)
