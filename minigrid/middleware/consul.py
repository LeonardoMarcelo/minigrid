"""Cliente do Consul — serviço de nomes e coordenação (requisito F).

Fala a API HTTP diretamente, em vez de usar uma biblioteca de Consul. Três
motivos: a API é simples, uma dependência menos, e o relatório pode classificar
este fluxo honestamente como HTTP/REST, que é o que ele é.

Este arquivo cresce em duas etapas. Aqui está o armazém de chave e valor, que é
onde vivem o estado das tarefas e os checkpoints. O registro de serviços, as
sessões e o lock de liderança entram na Tarefa 7, na mesma classe.
"""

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
        import base64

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
