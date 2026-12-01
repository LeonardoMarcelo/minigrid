"""Executor de tarefas e tarefas de exemplo (requisito E: mobilidade fraca).

O trabalhador recebe CÓDIGO junto com os dados, instancia e executa. Estes
testes cobrem as três coisas que podem dar errado nisso e que o sistema não
pode deixar quebrar o trabalhador:

- código que lança exceção
- código que não termina
- código sem o ponto de entrada combinado

E a propriedade que faz a migração valer: a tarefa retomada de um checkpoint
produz o MESMO resultado que a mesma tarefa sem interrupção. Sem isso, migrar
seria perder correção em troca de disponibilidade.
"""

import pytest

from conftest import rodar_com_interrupcao, rodar_completo, rodar_um_bloco
from minigrid.tarefas_exemplo import contar_primos, monte_carlo_pi
from minigrid.tipos import (
    Afinidade,
    DescritorTarefa,
    PedidoDeMigracao,
    Runtime,
    TarefaExcedeuTempo,
    TarefaFalhou,
    validar_neutro,
)
from minigrid.trabalhador.executor import executar_tarefa


def descritor(codigo: str, entrada: dict | None = None) -> DescritorTarefa:
    return DescritorTarefa(
        id_tarefa="t-exec",
        runtime=Runtime.PYTHON,
        afinidade=Afinidade.QUALQUER,
        codigo=codigo,
        ponto_de_entrada="executar",
        entrada=entrada or {},
    )


# --- o executor -----------------------------------------------------------


def test_tarefa_simples_devolve_resultado():
    d = descritor(
        codigo="def executar(entrada, estado, salvar):\n return {'soma': entrada['a']+1}",
        entrada={"a": 41},
    )
    assert executar_tarefa(d, None, lambda *_: None) == {"soma": 42}


def test_tarefa_retomada_de_checkpoint_continua_de_onde_parou():
    codigo = (
        "def executar(entrada, estado, salvar):\n"
        " i = (estado or {}).get('i', 0)\n"
        " while i < 4:\n  i += 1\n  salvar({'i': i}, f'{i/4:.2f}')\n"
        " return {'i': i}"
    )
    salvos = []
    assert executar_tarefa(descritor(codigo=codigo), {"i": 3}, lambda e, p: salvos.append(e)) == {
        "i": 4
    }
    assert salvos == [{"i": 4}]


def test_tarefa_que_lanca_excecao_vira_falha_com_detalhe():
    """Foco de revisão 5, primeira metade."""
    d = descritor(codigo="def executar(entrada, estado, salvar):\n raise ValueError('ops')")
    with pytest.raises(TarefaFalhou, match="ops"):
        executar_tarefa(d, None, lambda *_: None)


def test_tarefa_que_nao_termina_e_interrompida_pelo_limite_de_tempo():
    """Foco de revisão 5, segunda metade: o trabalhador continua vivo."""
    d = descritor(codigo="def executar(entrada, estado, salvar):\n while True: pass")
    with pytest.raises(TarefaExcedeuTempo):
        executar_tarefa(d, None, lambda *_: None, limite_segundos=2)


def test_trabalhador_segue_usavel_depois_de_uma_tarefa_que_estourou_o_tempo():
    """O limite de tempo não pode deixar resíduo que envenene a próxima tarefa."""
    ruim = descritor(codigo="def executar(entrada, estado, salvar):\n while True: pass")
    with pytest.raises(TarefaExcedeuTempo):
        executar_tarefa(ruim, None, lambda *_: None, limite_segundos=1)

    bom = descritor(
        codigo="def executar(entrada, estado, salvar):\n return {'ok': 1}",
    )
    assert executar_tarefa(bom, None, lambda *_: None) == {"ok": 1}


def test_ponto_de_entrada_ausente_vira_falha():
    with pytest.raises(TarefaFalhou, match="executar"):
        executar_tarefa(descritor(codigo="x = 1"), None, lambda *_: None)


def test_ponto_de_entrada_que_nao_e_funcao_vira_falha():
    with pytest.raises(TarefaFalhou, match="executar"):
        executar_tarefa(descritor(codigo="executar = 42"), None, lambda *_: None)


def test_codigo_com_erro_de_sintaxe_vira_falha():
    with pytest.raises(TarefaFalhou):
        executar_tarefa(descritor(codigo="def executar(:::"), None, lambda *_: None)


# --- tarefas de exemplo ---------------------------------------------------


def test_monte_carlo_migrado_da_o_mesmo_resultado_que_sem_migrar():
    """A semente vive no checkpoint; migrar não muda o número."""
    de_uma_vez = rodar_completo(monte_carlo_pi, {"amostras": 400000, "semente": 7})
    aos_pedacos = rodar_com_interrupcao(
        monte_carlo_pi, {"amostras": 400000, "semente": 7}, interromper_no_bloco=2
    )
    assert de_uma_vez == aos_pedacos


def test_checkpoint_do_monte_carlo_e_neutro_de_arquitetura():
    _, estado = rodar_um_bloco(monte_carlo_pi, {"amostras": 200000, "semente": 7})
    validar_neutro(estado)


def test_monte_carlo_devolve_pi_como_string_decimal():
    """Nunca float: é o que permite comparar resultado entre arquiteturas."""
    r = rodar_completo(monte_carlo_pi, {"amostras": 200000, "semente": 7})
    assert isinstance(r["pi"], str)
    assert 3.0 < float(r["pi"]) < 3.3


def test_contar_primos_migrado_da_o_mesmo_resultado():
    entrada = {"inicio": 2, "fim": 50000}
    assert rodar_completo(contar_primos, entrada) == rodar_com_interrupcao(
        contar_primos, entrada, interromper_no_bloco=2
    )


def test_contar_primos_acerta_um_valor_conhecido():
    """Há 1229 primos abaixo de 10000 — âncora independente do nosso código."""
    assert rodar_completo(contar_primos, {"inicio": 2, "fim": 10000})["achados"] == 1229


def test_checkpoint_do_contar_primos_e_neutro():
    _, estado = rodar_um_bloco(contar_primos, {"inicio": 2, "fim": 50000})
    validar_neutro(estado)


def test_progresso_reportado_tem_duas_casas_decimais():
    """Formato fixo é o que faz a comparação lexicográfica de progresso valer."""
    progressos = []
    monte_carlo_pi.executar(
        {"amostras": 300000, "semente": 7}, None, lambda _e, p: progressos.append(p)
    )
    assert progressos and all(len(p.split(".")[1]) == 2 for p in progressos)
    assert progressos[-1] == "1.00"


# --- o gatilho de sobrecarga atravessando o executor REAL ------------------
# Esta seção existe porque o conserto que a tornou possível não tinha teste.
#
# `PedidoDeMigracao` é levantada pelo `salvar` do trabalhador quando o nó se
# detecta sobrecarregado, e tem de atravessar o quadro da tarefa até o
# trabalhador SEM ser convertida em falha. O executor tem um `except
# PedidoDeMigracao: raise` explícito antes do `except Exception` genérico
# justamente para isso.
#
# Esse conserto já custou seis testes uma vez, e mesmo assim ficou
# desprotegido: os testes de integração do trabalhador injetam um dublê
# (`_executar_sem_alarme`) que REIMPLEMENTA a linha consertada, inclusive o
# `raise`. Apagar as linhas do executor real deixava os 196 testes verdes
# enquanto o terceiro gatilho de migração parava de funcionar em produção.


def test_pedido_de_migracao_atravessa_o_executor_real_sem_virar_falha():
    """O `except Exception` genérico não pode engolir o pedido de migração.

    Se engolir, a tarefa é marcada `falhou` — confirmada e removida da fila —
    em vez de devolvida para outro nó. O gatilho de sobrecarga do requisito E
    deixa de existir, e o sintoma (tarefas falhando sob carga) não aponta para
    a causa.
    """
    codigo = (
        "def executar(entrada, estado, salvar):\n"
        "    salvar({'passo': 1}, '0.10')\n"
        "    return {'nunca': 'chega aqui'}\n"
    )

    def salvar_que_pede_migracao(_estado, _progresso):
        raise PedidoDeMigracao("nó sobrecarregado")

    with pytest.raises(PedidoDeMigracao):
        executar_tarefa(descritor(codigo), {}, salvar_que_pede_migracao)


def test_pedido_de_migracao_nao_e_confundido_com_falha_de_codigo():
    """A distinção que importa: erro do código do usuário SIM vira TarefaFalhou."""
    codigo = (
        "def executar(entrada, estado, salvar):\n"
        "    raise ValueError('defeito de verdade na tarefa')\n"
    )
    with pytest.raises(TarefaFalhou) as erro:
        executar_tarefa(descritor(codigo), {}, lambda e, p: None)
    assert "defeito de verdade" in str(erro.value)
    # E não é o inverso: uma falha de código não pode virar pedido de migração,
    # senão a tarefa voltaria à fila para falhar em laço em todos os nós.
    assert not isinstance(erro.value, PedidoDeMigracao)
