"""Estimativa de pi por Monte Carlo, em blocos e com checkpoint.

Esta é a tarefa de demonstração principal do sistema, e ela foi desenhada para
provar a propriedade mais difícil do requisito E: **migrar não muda o
resultado**.

Como isso é conseguido: cada bloco sorteia com um gerador próprio, semeado por
`semente_base + indice_do_bloco`. O bloco 3 produz os mesmos números quer seja
o quarto bloco de uma execução contínua, quer seja o primeiro bloco depois de
uma retomada em outra máquina, de outra arquitetura. Sem isso, uma tarefa
migrada daria um pi diferente da mesma tarefa não migrada, e a demonstração
ficaria ambígua — teria mostrado que a tarefa sobrevive, sem mostrar que ela
sobrevive CORRETA.

O estado do checkpoint contém só `int` e `str`, nunca `float`: é o que permite
um checkpoint escrito em `aarch64` ser retomado em `x86_64`. O próprio pi sai
como string decimal pelo mesmo motivo.
"""

import random

AMOSTRAS_POR_BLOCO = 100_000


def executar(entrada: dict, estado: dict | None, salvar) -> dict:
    amostras = int(entrada.get("amostras", 1_000_000))
    semente_base = int(entrada.get("semente", 1))

    atual = estado or {
        "bloco": 0,
        "acertos": 0,
        "feitas": 0,
        "semente": semente_base,
    }

    while atual["feitas"] < amostras:
        bloco = atual["bloco"]
        quantas = min(AMOSTRAS_POR_BLOCO, amostras - atual["feitas"])

        # Gerador novo por bloco, semeado de forma determinística. É esta
        # linha que torna o resultado independente de migração.
        sorteio = random.Random(atual["semente"] + bloco)
        acertos_do_bloco = 0
        for _ in range(quantas):
            x = sorteio.random()
            y = sorteio.random()
            if x * x + y * y <= 1.0:
                acertos_do_bloco += 1

        atual = {
            "bloco": bloco + 1,
            "acertos": atual["acertos"] + acertos_do_bloco,
            "feitas": atual["feitas"] + quantas,
            "semente": atual["semente"],
        }
        salvar(atual, f"{atual['feitas'] / amostras:.2f}")

    pi = 4.0 * atual["acertos"] / atual["feitas"]
    return {
        "pi": f"{pi:.6f}",
        "amostras": atual["feitas"],
        "acertos": atual["acertos"],
        "blocos": atual["bloco"],
    }
