package br.minigrid.jvm;

import java.util.Map;
import java.util.function.BiConsumer;

/**
 * O contrato que toda tarefa JVM cumpre — o espelho exato do contrato Python.
 *
 * <p>A simetria não é estética. É ela que permite o cliente submeter uma tarefa
 * JVM pela MESMA chamada {@code Submeter} com que submete uma tarefa Python,
 * mudando um campo do descritor — e é isso que o enunciado chama de
 * transparência de acesso.
 *
 * <p>{@code salvar} recebe o estado e o progresso como string decimal de duas
 * casas. String, e não double, porque o checkpoint tem de atravessar uma troca
 * de arquitetura de processador: ver {@link Checkpoints}.
 */
public interface TarefaMiniGrid {
    Map<String, Object> executar(
            Map<String, Object> entrada,
            Map<String, Object> estado,
            BiConsumer<Map<String, Object>, String> salvar);
}
