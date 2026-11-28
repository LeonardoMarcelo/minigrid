"""Contagem de primos em uma faixa, dividida em blocos com checkpoint.

A contraparte determinística do Monte Carlo: aqui não há sorteio nenhum, então
o resultado é trivialmente o mesmo com ou sem migração. Serve justamente por
isso — é a tarefa que dá para ancorar em um valor conhecido (há 1229 primos
abaixo de 10000), o que torna o teste independente do nosso próprio código.

É também a tarefa que consome CPU de forma previsível, o que a faz a escolha
certa para medir e comparar os ambientes de virtualização do requisito D.
"""

FAIXA_POR_BLOCO = 10_000


def _e_primo(n: int) -> bool:
    if n < 2:
        return False
    if n < 4:
        return True
    if n % 2 == 0:
        return False
    divisor = 3
    while divisor * divisor <= n:
        if n % divisor == 0:
            return False
        divisor += 2
    return True


def executar(entrada: dict, estado: dict | None, salvar) -> dict:
    inicio = int(entrada.get("inicio", 2))
    fim = int(entrada.get("fim", 100_000))
    total = max(1, fim - inicio)

    atual = estado or {"faixa": 0, "achados": 0}

    while True:
        comeco = inicio + atual["faixa"] * FAIXA_POR_BLOCO
        if comeco >= fim:
            break
        termino = min(comeco + FAIXA_POR_BLOCO, fim)

        achados_no_bloco = sum(1 for n in range(comeco, termino) if _e_primo(n))

        atual = {
            "faixa": atual["faixa"] + 1,
            "achados": atual["achados"] + achados_no_bloco,
        }
        percorrido = min(atual["faixa"] * FAIXA_POR_BLOCO, total)
        salvar(atual, f"{percorrido / total:.2f}")

    return {
        "achados": atual["achados"],
        "inicio": inicio,
        "fim": fim,
        "faixas": atual["faixa"],
    }
