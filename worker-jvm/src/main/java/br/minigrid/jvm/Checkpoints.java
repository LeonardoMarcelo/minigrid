package br.minigrid.jvm;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;

/**
 * Serialização de checkpoint neutra de arquitetura — o lado Java da regra.
 *
 * <p>A promessa central do requisito E é que uma tarefa interrompida em um nó
 * possa retomar em outro, de outra arquitetura. Para o checkpoint atravessar,
 * ele não pode conter nada dependente de representação de máquina.
 *
 * <p>O Python impõe isso em {@code validar_neutro}. Esta classe impõe o MESMO
 * contrato aqui, e a simetria é o que importa: um checkpoint escrito por uma
 * tarefa JVM precisa ser legível por ferramenta Python, e vice-versa. Se só um
 * dos lados validasse, o outro seria o que quebraria a promessa.
 *
 * <p>{@code Double} e {@code Float} são REJEITADOS. Número fracionário entra
 * como string decimal. É a mesma decisão do lado Python, pelo mesmo motivo: a
 * representação binária de ponto flutuante é o oposto de neutra.
 */
public final class Checkpoints {
    private static final ObjectMapper JSON = new ObjectMapper();

    private Checkpoints() {}

    /** Lança {@link Falhas.CheckpointNaoNeutro} se algo não atravessar. */
    public static void validarNeutro(Object valor, String caminho) {
        if (valor == null || valor instanceof String || valor instanceof Boolean) {
            return;
        }
        if (valor instanceof Integer || valor instanceof Long || valor instanceof Short) {
            return;
        }
        if (valor instanceof Double || valor instanceof Float) {
            throw new Falhas.CheckpointNaoNeutro(
                    caminho + ": ponto flutuante não é neutro de arquitetura — sua "
                    + "representação é binária. Guarde como string decimal. Valor: " + valor);
        }
        if (valor instanceof Map<?, ?> mapa) {
            for (Map.Entry<?, ?> entrada : mapa.entrySet()) {
                if (!(entrada.getKey() instanceof String)) {
                    throw new Falhas.CheckpointNaoNeutro(
                            caminho + ": chave de checkpoint tem de ser String");
                }
                validarNeutro(entrada.getValue(), caminho + "." + entrada.getKey());
            }
            return;
        }
        if (valor instanceof List<?> lista) {
            for (int i = 0; i < lista.size(); i++) {
                validarNeutro(lista.get(i), caminho + "[" + i + "]");
            }
            return;
        }
        throw new Falhas.CheckpointNaoNeutro(
                caminho + ": tipo " + valor.getClass().getSimpleName()
                + " não atravessa troca de arquitetura. Em checkpoint só entram "
                + "String, inteiro, Boolean, null, List e Map.");
    }

    public static String paraJson(Object valor) {
        try {
            return JSON.writeValueAsString(valor);
        } catch (Exception erro) {
            throw new Falhas.TarefaFalhou("não foi possível serializar: " + erro.getMessage(), erro);
        }
    }

    @SuppressWarnings("unchecked")
    public static Map<String, Object> deJson(String texto) {
        try {
            return JSON.readValue(texto, Map.class);
        } catch (Exception erro) {
            // Mesma decisão do lado Python: checkpoint ilegível equivale a
            // checkpoint ausente, e a tarefa recomeça. Estourar aqui mataria o
            // trabalhador em laço de reentrega.
            return null;
        }
    }
}
