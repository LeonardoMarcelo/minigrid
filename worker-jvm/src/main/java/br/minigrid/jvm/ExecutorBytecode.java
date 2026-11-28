package br.minigrid.jvm;

import java.io.File;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BiConsumer;

/**
 * Executa bytecode recebido pela rede — a mobilidade fraca na JVM (requisito E).
 *
 * <p>Este é o coração do segundo tipo de virtualização do requisito D, e vale
 * precisar o que a JVM está IMITANDO aqui, porque é isso que o relatório tem de
 * explicar: ela imita um <b>conjunto de instruções abstrato</b> (o bytecode) mais
 * a biblioteca padrão. O contêiner, por contraste, não imita instrução nenhuma —
 * ele usa o kernel do hospedeiro e apenas restringe a visão dos recursos.
 *
 * <p>A consequência prática é grande e aparece na demonstração: o MESMO
 * {@code .jar} roda em {@code x86_64} e em {@code aarch64} sem recompilar. A
 * migração entre arquiteturas heterogêneas, que para código nativo exigiria
 * recompilação, aqui é o comportamento padrão do runtime.
 *
 * <p>Cada tarefa recebe um {@link URLClassLoader} próprio, descartado ao fim.
 * Dois motivos: duas tarefas podem trazer classes de mesmo nome e versões
 * diferentes sem colidir, e o descarte libera as classes para coleta — sem isso
 * um worker de vida longa acumularia metaspace até morrer.
 */
public final class ExecutorBytecode {

    private ExecutorBytecode() {}

    /**
     * Grava o jar, carrega a classe, executa com limite de tempo e limpa.
     *
     * @param jarBase64 o jar da tarefa, como veio na mensagem
     * @param nomeClasse classe que implementa {@link TarefaMiniGrid}
     * @param limiteSegundos tempo máximo; estourar lança {@link Falhas.TarefaExcedeuTempo}
     */
    public static Map<String, Object> executar(
            String jarBase64,
            String nomeClasse,
            Map<String, Object> entrada,
            Map<String, Object> estado,
            BiConsumer<Map<String, Object>, String> salvar,
            int limiteSegundos) {

        Path diretorio = null;
        try {
            // O jar vai para disco porque um ClassLoader precisa de URL. O
            // diretório temporário é, ele mesmo, um dos "recursos locais que
            // precisam ser reestabelecidos no destino" de que fala o requisito
            // E: uma tarefa migrada não herda nada dele.
            diretorio = Files.createTempDirectory("minigrid-jvm-");
            Path jar = diretorio.resolve("tarefa.jar");
            Files.write(jar, Base64.getDecoder().decode(jarBase64));

            return comClassLoader(jar, nomeClasse, entrada, estado, salvar, limiteSegundos);
        } catch (Falhas.TarefaFalhou erro) {
            throw erro;
        } catch (Exception erro) {
            throw new Falhas.TarefaFalhou("não foi possível carregar a tarefa: " + erro, erro);
        } finally {
            apagar(diretorio);
        }
    }

    private static Map<String, Object> comClassLoader(
            Path jar,
            String nomeClasse,
            Map<String, Object> entrada,
            Map<String, Object> estado,
            BiConsumer<Map<String, Object>, String> salvar,
            int limiteSegundos) throws Exception {

        URL[] urls = {jar.toUri().toURL()};
        try (URLClassLoader carregador =
                new URLClassLoader(urls, ExecutorBytecode.class.getClassLoader())) {

            Class<?> classe = carregador.loadClass(nomeClasse);
            if (!TarefaMiniGrid.class.isAssignableFrom(classe)) {
                throw new Falhas.TarefaFalhou(
                        nomeClasse + " não implementa TarefaMiniGrid");
            }
            TarefaMiniGrid tarefa =
                    (TarefaMiniGrid) classe.getDeclaredConstructor().newInstance();

            return comLimiteDeTempo(tarefa, entrada, estado, salvar, limiteSegundos);
        }
    }

    /**
     * Roda a tarefa em thread própria e desiste dela se passar do prazo.
     *
     * <p>A thread é <i>daemon</i> e é INTERROMPIDA, não morta: a JVM não oferece
     * parada forçada de thread, e {@code Thread.stop} foi removido justamente
     * porque deixava estado inconsistente. Uma tarefa que ignore a interrupção
     * continua rodando até o processo sair — e essa é uma diferença honesta em
     * relação ao limite por {@code SIGALRM} do lado Python, que interrompe o
     * interpretador no próximo bytecode. Vai declarada no relatório.
     */
    /**
     * Visível ao pacote de propósito: o limite de tempo é lógica própria e
     * merece teste direto, sem ter de fabricar um jar só para alcançá-lo.
     * Misturar as duas coisas num teste só esconderia qual delas falhou.
     */
    static Map<String, Object> comLimiteDeTempo(
            TarefaMiniGrid tarefa,
            Map<String, Object> entrada,
            Map<String, Object> estado,
            BiConsumer<Map<String, Object>, String> salvar,
            int limiteSegundos) throws InterruptedException {

        AtomicReference<Map<String, Object>> resultado = new AtomicReference<>();
        AtomicReference<Throwable> falha = new AtomicReference<>();

        Thread execucao = new Thread(() -> {
            try {
                resultado.set(tarefa.executar(entrada, estado, salvar));
            } catch (Throwable erro) {
                falha.set(erro);
            }
        }, "tarefa-jvm");
        execucao.setDaemon(true);
        execucao.start();
        execucao.join(limiteSegundos * 1000L);

        if (execucao.isAlive()) {
            execucao.interrupt();
            throw new Falhas.TarefaExcedeuTempo(
                    "a tarefa passou de " + limiteSegundos + "s e foi interrompida");
        }
        if (falha.get() != null) {
            Throwable erro = falha.get();
            if (erro instanceof Falhas.TarefaFalhou falhaDominio) {
                throw falhaDominio;
            }
            throw new Falhas.TarefaFalhou(String.valueOf(erro.getMessage()), erro);
        }
        return resultado.get();
    }

    private static void apagar(Path diretorio) {
        if (diretorio == null) {
            return;
        }
        try (var caminhos = Files.walk(diretorio)) {
            caminhos.sorted((a, b) -> b.getNameCount() - a.getNameCount())
                    .map(Path::toFile)
                    .forEach(File::delete);
        } catch (Exception ignorado) {
            // Diretório temporário órfão não impede o worker de continuar.
        }
    }
}
