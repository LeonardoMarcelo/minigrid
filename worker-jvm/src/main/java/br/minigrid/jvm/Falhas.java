package br.minigrid.jvm;

/** Exceções de domínio, espelhando as de {@code minigrid/tipos.py}. */
public final class Falhas {
    private Falhas() {}

    /** O código da tarefa falhou. Reentregar não resolve. */
    public static class TarefaFalhou extends RuntimeException {
        public TarefaFalhou(String mensagem) { super(mensagem); }
        public TarefaFalhou(String mensagem, Throwable causa) { super(mensagem, causa); }
    }

    /** A tarefa passou do limite de tempo e foi interrompida. */
    public static class TarefaExcedeuTempo extends TarefaFalhou {
        public TarefaExcedeuTempo(String mensagem) { super(mensagem); }
    }

    /**
     * Estado de checkpoint com dado que não atravessa troca de arquitetura.
     *
     * <p>Mesma regra do Python, imposta do lado Java: ver {@link Checkpoints}.
     */
    public static class CheckpointNaoNeutro extends RuntimeException {
        public CheckpointNaoNeutro(String mensagem) { super(mensagem); }
    }
}
