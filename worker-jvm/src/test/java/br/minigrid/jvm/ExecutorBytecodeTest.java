package br.minigrid.jvm;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

/**
 * Testes do trabalhador em máquina virtual de processo (requisito D).
 *
 * <p>O que mais importa aqui é a SIMETRIA com o lado Python: a validação de
 * neutralidade de checkpoint tem de recusar as mesmas coisas, porque é disso
 * que depende um checkpoint escrito aqui ser legível lá.
 */
class ExecutorBytecodeTest {

    @Test
    @DisplayName("ponto flutuante é recusado no checkpoint, como no lado Python")
    void recusaPontoFlutuante() {
        Map<String, Object> estado = new HashMap<>();
        estado.put("acertos", 0.5);
        assertThrows(Falhas.CheckpointNaoNeutro.class,
                () -> Checkpoints.validarNeutro(estado, "estado"));
    }

    @Test
    @DisplayName("inteiro, String, Boolean, null, List e Map atravessam")
    void aceitaTiposNeutros() {
        Map<String, Object> estado = new HashMap<>();
        estado.put("bloco", 3);
        estado.put("pi", "3.141593");
        estado.put("ok", true);
        estado.put("nada", null);
        estado.put("feitos", List.of("a", "b"));
        estado.put("aninhado", Map.of("x", 1));
        Checkpoints.validarNeutro(estado, "estado");
    }

    @Test
    @DisplayName("a validação desce em estrutura aninhada")
    void desceEmEstruturaAninhada() {
        Map<String, Object> estado = Map.of("a", Map.of("b", List.of(1, 2.5)));
        assertThrows(Falhas.CheckpointNaoNeutro.class,
                () -> Checkpoints.validarNeutro(estado, "estado"));
    }

    @Test
    @DisplayName("checkpoint ilegível equivale a ausente, não a erro")
    void jsonInvalidoDevolveNulo() {
        assertEquals(null, Checkpoints.deJson("{isso nao e json"));
    }

    @Test
    @DisplayName("a tarefa de exemplo roda e devolve pi como string decimal")
    void tarefaDeExemploRoda() {
        Map<String, Object> entrada = Map.of("amostras", 200_000, "semente", 7);
        Map<String, Object> resultado =
                new br.minigrid.tarefas.MonteCarloPi().executar(entrada, null, (e, p) -> {});
        assertNotNull(resultado.get("pi"));
        assertTrue(resultado.get("pi") instanceof String, "pi tem de ser String");
        double pi = Double.parseDouble((String) resultado.get("pi"));
        assertTrue(pi > 3.0 && pi < 3.3, "pi fora da faixa: " + pi);
    }

    @Test
    @DisplayName("migrar não muda o resultado: a semente vive no checkpoint")
    void migrarNaoMudaOResultado() {
        Map<String, Object> entrada = Map.of("amostras", 400_000, "semente", 7);
        var tarefa = new br.minigrid.tarefas.MonteCarloPi();

        Map<String, Object> deUmaVez = tarefa.executar(entrada, null, (e, p) -> {});

        // Interrompe no segundo checkpoint e retoma em uma chamada NOVA, que é
        // como a migração acontece de verdade.
        Map<String, Object> capturado = new HashMap<>();
        int[] salvos = {0};
        try {
            tarefa.executar(entrada, null, (estado, progresso) -> {
                capturado.clear();
                capturado.putAll(estado);
                if (++salvos[0] >= 2) {
                    throw new Interrompe();
                }
            });
        } catch (Interrompe ignorado) {
            // esperado
        }
        assertTrue(!capturado.isEmpty(), "nenhum checkpoint foi salvo");
        Map<String, Object> retomado =
                new br.minigrid.tarefas.MonteCarloPi().executar(entrada, capturado, (e, p) -> {});

        assertEquals(deUmaVez.get("pi"), retomado.get("pi"));
        assertEquals(deUmaVez.get("acertos"), retomado.get("acertos"));
    }

    @Test
    @DisplayName("o checkpoint da tarefa de exemplo é neutro de arquitetura")
    void checkpointDaTarefaEhNeutro() {
        Map<String, Object> capturado = new HashMap<>();
        try {
            new br.minigrid.tarefas.MonteCarloPi()
                    .executar(Map.of("amostras", 200_000, "semente", 7), null,
                            (estado, progresso) -> {
                                capturado.putAll(estado);
                                throw new Interrompe();
                            });
        } catch (Interrompe ignorado) {
            // esperado
        }
        Checkpoints.validarNeutro(capturado, "estado");
    }

    @Test
    @DisplayName("o progresso tem duas casas decimais, como no lado Python")
    void progressoTemDuasCasas() {
        var progressos = new java.util.ArrayList<String>();
        new br.minigrid.tarefas.MonteCarloPi()
                .executar(Map.of("amostras", 300_000, "semente", 7), null,
                        (estado, progresso) -> progressos.add(progresso));
        assertTrue(!progressos.isEmpty());
        progressos.forEach(p ->
                assertEquals(2, p.length() - p.indexOf('.') - 1, "progresso: " + p));
        assertEquals("1.00", progressos.get(progressos.size() - 1));
    }

    @Test
    @DisplayName("tarefa que não termina levanta TarefaExcedeuTempo")
    void tarefaQueNaoTerminaEhInterrompida() {
        // Testa o LIMITE DE TEMPO, sem jar no caminho. A primeira versão deste
        // teste usava um jar inválido e falhava no carregamento antes de
        // chegar ao limite — provava o caminho errado e passava a impressão
        // de cobrir o certo.
        TarefaMiniGrid naoTermina = (entrada, estado, salvar) -> {
            while (!Thread.currentThread().isInterrupted()) {
                // queima CPU de propósito
            }
            return Map.of();
        };
        assertThrows(Falhas.TarefaExcedeuTempo.class, () ->
                ExecutorBytecode.comLimiteDeTempo(naoTermina, Map.of(), null, (e, p) -> {}, 1));
    }

    @Test
    @DisplayName("tarefa que lança exceção vira TarefaFalhou com a mensagem original")
    void excecaoDaTarefaViraTarefaFalhou() {
        TarefaMiniGrid explode = (entrada, estado, salvar) -> {
            throw new IllegalStateException("explodiu");
        };
        Falhas.TarefaFalhou erro = assertThrows(Falhas.TarefaFalhou.class, () ->
                ExecutorBytecode.comLimiteDeTempo(explode, Map.of(), null, (e, p) -> {}, 5));
        assertTrue(String.valueOf(erro.getMessage()).contains("explodiu"), erro.getMessage());
    }

    @Test
    @DisplayName("tarefa que termina dentro do prazo devolve o resultado")
    void tarefaRapidaDevolveResultado() throws Exception {
        TarefaMiniGrid rapida = (entrada, estado, salvar) -> Map.of("ok", 1);
        assertEquals(Map.of("ok", 1),
                ExecutorBytecode.comLimiteDeTempo(rapida, Map.of(), null, (e, p) -> {}, 5));
    }

    @Test
    @DisplayName("jar ilegível vira TarefaFalhou, não erro cru")
    void jarIlegivelViraTarefaFalhou() {
        assertThrows(Falhas.TarefaFalhou.class, () ->
                ExecutorBytecode.executar(
                        "nao-e-base64-valido!!!", "x.Y", Map.of(), null, (e, p) -> {}, 5));
    }

    @Test
    @DisplayName("o worker atende a fila jvm.qualquer")
    void atendeFilaJvm() {
        assertEquals(List.of("minigrid.tarefas.jvm.qualquer"), WorkerJvm.filasAtendidas());
    }

    /** Sinal interno de interrupção, só para os testes. */
    private static final class Interrompe extends RuntimeException {}
}
