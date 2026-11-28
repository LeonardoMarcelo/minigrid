package br.minigrid.tarefas;

import br.minigrid.jvm.TarefaMiniGrid;
import java.util.HashMap;
import java.util.Map;
import java.util.Random;
import java.util.function.BiConsumer;

/**
 * A MESMA tarefa do lado Python, em bytecode — e é esse o ponto.
 *
 * <p>Com a mesma semente e o mesmo número de amostras, esta implementação
 * produz o MESMO pi que {@code minigrid/tarefas_exemplo/monte_carlo_pi.py}?
 * Não: {@code java.util.Random} e o Mersenne Twister do Python são geradores
 * diferentes, e nenhuma disciplina de serialização conserta isso.
 *
 * <p>Essa limitação é informação, não defeito, e o relatório a declara: a
 * migração entre arquiteturas é transparente DENTRO de um runtime, porque o
 * checkpoint é neutro; entre runtimes DIFERENTES ela depende de o algoritmo ser
 * determinístico de forma independente da implementação. Uma tarefa que conte
 * primos migra de Python para JVM sem alterar o resultado; uma que sorteia, não.
 *
 * <p>O que esta tarefa prova é o que o requisito D pede: o mesmo {@code .jar}
 * roda em {@code x86_64} e {@code aarch64} sem recompilar, e o checkpoint que
 * ela escreve é legível pelo lado Python.
 */
public class MonteCarloPi implements TarefaMiniGrid {

    private static final int AMOSTRAS_POR_BLOCO = 100_000;

    @Override
    public Map<String, Object> executar(
            Map<String, Object> entrada,
            Map<String, Object> estado,
            BiConsumer<Map<String, Object>, String> salvar) {

        int amostras = inteiro(entrada, "amostras", 1_000_000);
        int sementeBase = inteiro(entrada, "semente", 1);

        int bloco = estado == null ? 0 : inteiro(estado, "bloco", 0);
        long acertos = estado == null ? 0 : inteiro(estado, "acertos", 0);
        int feitas = estado == null ? 0 : inteiro(estado, "feitas", 0);
        int semente = estado == null ? sementeBase : inteiro(estado, "semente", sementeBase);

        while (feitas < amostras) {
            int quantas = Math.min(AMOSTRAS_POR_BLOCO, amostras - feitas);

            // Gerador novo por bloco, semeado de forma determinística: é o que
            // torna o resultado independente de quantas vezes a tarefa migrou.
            Random sorteio = new Random(semente + bloco);
            long acertosDoBloco = 0;
            for (int i = 0; i < quantas; i++) {
                double x = sorteio.nextDouble();
                double y = sorteio.nextDouble();
                if (x * x + y * y <= 1.0) {
                    acertosDoBloco++;
                }
            }

            bloco += 1;
            acertos += acertosDoBloco;
            feitas += quantas;

            Map<String, Object> novo = new HashMap<>();
            // Só inteiro e String no checkpoint: `Checkpoints.validarNeutro`
            // recusaria um Double, do mesmo jeito que o lado Python recusa.
            novo.put("bloco", bloco);
            novo.put("acertos", (int) acertos);
            novo.put("feitas", feitas);
            novo.put("semente", semente);
            salvar(salvar, novo, feitas, amostras);
        }

        double pi = 4.0 * acertos / feitas;
        Map<String, Object> resultado = new HashMap<>();
        resultado.put("pi", String.format(java.util.Locale.ROOT, "%.6f", pi));
        resultado.put("amostras", feitas);
        resultado.put("acertos", (int) acertos);
        resultado.put("blocos", bloco);
        resultado.put("runtime", "jvm");
        resultado.put("arquitetura", System.getProperty("os.arch"));
        return resultado;
    }

    private static void salvar(
            BiConsumer<Map<String, Object>, String> salvar,
            Map<String, Object> estado, int feitas, int amostras) {
        String progresso =
                String.format(java.util.Locale.ROOT, "%.2f", (double) feitas / amostras);
        salvar.accept(estado, progresso);
    }

    private static int inteiro(Map<String, Object> mapa, String chave, int padrao) {
        Object valor = mapa.get(chave);
        if (valor instanceof Number numero) {
            return numero.intValue();
        }
        if (valor instanceof String texto) {
            try {
                return Integer.parseInt(texto);
            } catch (NumberFormatException ignorado) {
                return padrao;
            }
        }
        return padrao;
    }
}
