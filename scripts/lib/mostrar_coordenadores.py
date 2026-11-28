"""Imprime as réplicas do coordenador e qual é a líder.

Script à parte, e não um `python -c` espremido dentro do shell: a primeira
versão disto era um one-liner com `chr(73)+chr(68)` para escapar aspas, e
ficou ilegível a ponto de estar quebrado sem ninguém notar. Código que entra
no vídeo precisa funcionar na primeira tentativa.

    curl -s localhost:8500/v1/health/service/coordenador?passing | python mostrar_coordenadores.py
"""

import json
import sys


def main() -> int:
    try:
        instancias = json.load(sys.stdin)
    except (ValueError, TypeError):
        print("  (resposta ilegível do serviço de nomes)")
        return 1

    if not instancias:
        print("  (nenhum coordenador registrado)")
        return 0

    for instancia in instancias:
        servico = instancia["Service"]
        papel = "LÍDER" if "lider" in (servico.get("Tags") or []) else "standby"
        endereco = servico.get("Address") or instancia["Node"]["Address"]
        print(f"  {servico['ID']:20} {endereco}:{servico.get('Port', ''):<8} {papel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
