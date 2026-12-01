"""Imprime o estado de uma fila de tarefas, do jeito que a cena precisa.

Script à parte, e não um `python3 -c` espremido no shell, pela mesma razão de
`mostrar_coordenadores.py`: a versão anterior disto era um one-liner com
aspas escapadas dentro de uma f-string — erro de sintaxe — e terminava em
`|| true`. O erro era engolido e a cena 2 do vídeo simplesmente não mostrava
a prova que ela anuncia. Código que entra na gravação precisa funcionar na
primeira tentativa, e para isso precisa ser testável.

    curl -s -u minigrid:minigrid localhost:15672/api/queues/%2F/<fila> \
      | python3 mostrar_fila.py

Por que `publicadas` e não só `esperando`: a API de gerenciamento do RabbitMQ
atualiza os contadores instantâneos em intervalos, então consultar logo após
submeter mostra zero mesmo havendo mensagem. `esperando` e `em_voo` são
fotografias sujeitas a essa corrida; `publicadas` é contador acumulado, só
cresce, e por isso é a prova estável de que a tarefa atravessou a fila.
"""

from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        fila = json.load(sys.stdin)
    except (ValueError, TypeError):
        print("  (resposta ilegível da interface do RabbitMQ)")
        return 1

    if not isinstance(fila, dict):
        print("  (resposta ilegível da interface do RabbitMQ)")
        return 1

    if "error" in fila or "name" not in fila:
        print("  (fila não encontrada — ela é declarada quando o sistema sobe)")
        return 1

    estatisticas = fila.get("message_stats") or {}
    durabilidade = "durável" if fila.get("durable") else "NÃO durável"

    print(f"  {fila['name']}  [{durabilidade}]")
    print(
        f"    esperando={fila.get('messages_ready', 0)}"
        f"  em_voo={fila.get('messages_unacknowledged', 0)}"
        f"  consumidores={fila.get('consumers', 0)}"
    )
    print(
        f"    acumulado desde que o sistema subiu:"
        f"  publicadas={estatisticas.get('publish', 0)}"
        f"  entregues={estatisticas.get('deliver_get', 0)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
