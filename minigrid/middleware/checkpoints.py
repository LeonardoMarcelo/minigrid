"""Repositório de checkpoints (requisito E do enunciado).

Um checkpoint é o que permite uma tarefa interrompida retomar em OUTRO nó, de
OUTRA arquitetura, do ponto onde parou. Toda a promessa de migração deste
sistema depende de uma única disciplina, imposta aqui:

    nada que dependa de representação de máquina entra no estado.

A validação acontece na ESCRITA, não na leitura. Validar ao ler seria tarde —
o dado ruim já estaria gravado, e quem o escreveu já teria ido embora. Falhar
na escrita devolve o erro a quem pode consertá-lo: o autor da tarefa.

Os checkpoints vivem no KV do Consul, e não em um banco à parte, por dois
motivos: são pequenos por construção, e assim o sistema tem um componente de
estado a menos para subir, operar e explicar.
"""

from datetime import UTC, datetime

from minigrid.middleware.consul import ClienteConsul
from minigrid.tipos import Checkpoint, validar_neutro

PREFIXO = "minigrid/checkpoints"


class RepositorioCheckpoints:
    """Salva e carrega o ponto de verificação de uma tarefa."""

    def __init__(self, consul: ClienteConsul):
        self._consul = consul

    def _chave(self, id_tarefa: str) -> str:
        return f"{PREFIXO}/{id_tarefa}"

    def salvar(
        self,
        id_tarefa: str,
        estado: dict,
        progresso: str,
        trabalhador: str,
        arquitetura: str,
    ) -> None:
        """Grava o checkpoint. Levanta `CheckpointNaoNeutro` sem gravar nada.

        `progresso` é string decimal de duas casas, de "0.00" a "1.00". Duas
        decisões em uma: string porque o checkpoint inteiro tem de ser neutro
        de arquitetura, e formato fixo porque assim a comparação de texto
        ordena corretamente — "0.30" < "0.90" < "1.00".
        """
        validar_neutro(estado)

        checkpoint = Checkpoint(
            estado=estado,
            progresso=progresso,
            instante=datetime.now(UTC).isoformat(timespec="milliseconds"),
            trabalhador=trabalhador,
            arquitetura=arquitetura,
        )
        self._consul.kv_escrever(self._chave(id_tarefa), checkpoint.para_json())

    def carregar(self, id_tarefa: str) -> Checkpoint | None:
        """Devolve o checkpoint, ou `None` se não houver um utilizável.

        `None` cobre três casos de propósito: chave ausente, conteúdo que não
        decodifica, e conteúdo sem os campos esperados. Nos três, o
        comportamento correto é o mesmo — a tarefa recomeça do zero. Isso
        custa computação; estourar custaria o trabalhador, e a tarefa entraria
        em laço de reentrega e morte.
        """
        bruto = self._consul.kv_ler(self._chave(id_tarefa))
        if not isinstance(bruto, dict):
            return None
        try:
            return Checkpoint.de_json(bruto)
        except (TypeError, KeyError, ValueError):
            return None

    def remover(self, id_tarefa: str) -> None:
        """Apaga o checkpoint. Chamado quando a tarefa conclui."""
        self._consul.kv_remover(self._chave(id_tarefa))
