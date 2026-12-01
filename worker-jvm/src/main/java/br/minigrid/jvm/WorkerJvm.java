package br.minigrid.jvm;

import com.rabbitmq.client.AMQP;
import com.rabbitmq.client.Channel;
import com.rabbitmq.client.Connection;
import com.rabbitmq.client.ConnectionFactory;
import com.rabbitmq.client.DefaultConsumer;
import com.rabbitmq.client.Envelope;
import com.rabbitmq.client.MessageProperties;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Trabalhador em máquina virtual de processo (requisitos D, E, G).
 *
 * <p>Roda FORA de contêiner, de propósito: o requisito G manda que o ambiente
 * virtual que não é contêiner seja iniciado por um script documentado, e é o
 * {@code scripts/iniciar-worker-jvm.sh} que o faz.
 *
 * <p>Consome a mesma exchange, as mesmas filas e o mesmo formato de mensagem
 * que os trabalhadores Python. Grava checkpoint nas mesmas chaves do Consul,
 * com a mesma disciplina de neutralidade. É essa uniformidade que torna o
 * requisito G verdadeiro sem caso especial: o sistema funciona antes deste nó
 * existir, e passa a usá-lo no instante em que ele começa a consumir — ninguém
 * reconfigura nada.
 */
public final class WorkerJvm {

    private static final String EXCHANGE_TAREFAS = "minigrid.tarefas";
    private static final String EXCHANGE_EVENTOS = "minigrid.eventos";
    private static final String FILA = "minigrid.tarefas.jvm.qualquer";
    private static final String TTL = "15s";

    private final String id;
    private final String arquitetura;
    private final ClienteConsul consul;
    private final Connection conexao;
    private final Channel canal;
    private final int limiteSegundos;
    private final CountDownLatch encerrar = new CountDownLatch(1);
    private final ScheduledExecutorService batidas =
            Executors.newSingleThreadScheduledExecutor(tarefa -> {
                Thread t = new Thread(tarefa, "batida-consul");
                t.setDaemon(true);
                return t;
            });

    private WorkerJvm(String consulEndereco, String amqpUrl, int limiteSegundos)
            throws Exception {
        // `os.arch` é a prova de heterogeneidade do lado JVM. Em um Graviton
        // devolve `aarch64`; em x86 devolve `amd64`. O MESMO jar nos dois.
        this.arquitetura = System.getProperty("os.arch");
        this.id = "trabalhador-jvm-" + hostname() + "-" + arquitetura;
        this.consul = new ClienteConsul(consulEndereco);
        this.limiteSegundos = limiteSegundos;

        ConnectionFactory fabrica = new ConnectionFactory();
        fabrica.setUri(amqpUrl);
        // `amqp://u:s@host:5672/` tem caminho VAZIO, e em AMQP isso é o vhost
        // "", não o padrão "/". O pika normaliza sozinho; o cliente Java não.
        // A mesma variável RABBITMQ servia os trabalhadores Python e derrubava
        // este com `NOT_ALLOWED - vhost  not found` — dois espaços, porque o
        // nome estava vazio. Normalizar aqui mantém UMA configuração para os
        // dois runtimes, que é o ponto do projeto.
        fabrica.setVirtualHost(vhostEfetivo(fabrica.getVirtualHost()));
        fabrica.setRequestedHeartbeat(30);
        fabrica.setAutomaticRecoveryEnabled(true);
        this.conexao = fabrica.newConnection("minigrid-worker-jvm");
        this.canal = conexao.createChannel();
    }

    /** Vhost vazio é o padrão "/", como o cliente Python entende. */
    static String vhostEfetivo(String declarado) {
        return (declarado == null || declarado.isEmpty()) ? "/" : declarado;
    }

    private static String hostname() {
        try {
            return java.net.InetAddress.getLocalHost().getHostName();
        } catch (Exception erro) {
            return "desconhecido";
        }
    }

    public static void main(String[] argumentos) throws Exception {
        String consulEndereco = ambiente("CONSUL", "localhost:8500");
        String amqp = ambiente("RABBITMQ", "amqp://minigrid:minigrid@localhost:5672/");
        int limite = Integer.parseInt(ambiente("LIMITE_TAREFA_SEGUNDOS", "300"));

        WorkerJvm worker = new WorkerJvm(consulEndereco, amqp, limite);
        Runtime.getRuntime().addShutdownHook(new Thread(worker::parar, "desligamento"));
        worker.iniciar();
    }

    private static String ambiente(String nome, String padrao) {
        String valor = System.getenv(nome);
        return (valor == null || valor.isBlank()) ? padrao : valor;
    }

    private void iniciar() throws Exception {
        // Declaração idempotente da topologia, igual ao lado Python: qualquer
        // componente pode subir primeiro.
        canal.exchangeDeclare(EXCHANGE_TAREFAS, "direct", true);
        canal.exchangeDeclare(EXCHANGE_EVENTOS, "topic", true);
        canal.queueDeclare(FILA, true, false, false, null);
        canal.queueBind(FILA, EXCHANGE_TAREFAS, "jvm.qualquer");
        canal.basicQos(1);

        consul.registrar(id, Map.of(
                "arquitetura", arquitetura,
                "ambiente", "jvm",
                "runtimes", "jvm",
                "cpus", String.valueOf(Runtime.getRuntime().availableProcessors()),
                "memoria_mb", String.valueOf(Runtime.getRuntime().maxMemory() / (1024 * 1024))),
                TTL);
        consul.baterCheck(id);
        batidas.scheduleAtFixedRate(this::baterSilencioso, 5, 5, TimeUnit.SECONDS);

        anunciarCatalogo();

        System.out.printf(
                "trabalhador JVM %s em %s (máquina virtual de processo), consumindo %s%n",
                id, arquitetura, FILA);

        canal.basicConsume(FILA, false, new DefaultConsumer(canal) {
            @Override
            public void handleDelivery(String etiqueta, Envelope envelope,
                                       AMQP.BasicProperties propriedades, byte[] corpo) {
                processar(envelope.getDeliveryTag(),
                        new String(corpo, StandardCharsets.UTF_8));
            }
        });

        encerrar.await();
    }

    private void baterSilencioso() {
        try {
            consul.baterCheck(id);
        } catch (Exception ignorado) {
            // Falha momentânea de rede não derruba o worker: o TTL dá margem
            // para várias batidas perdidas antes de marcar crítico.
        }
    }

    private void anunciarCatalogo() throws Exception {
        consul.kvEscrever("minigrid/catalogo/monte_carlo_pi_jvm", Map.of(
                "nome", "monte_carlo_pi_jvm",
                "tipo", "nativo",
                "interface", "bytecode JVM",
                "runtime", "jvm",
                "disponivel", true));
    }

    private void processar(long etiqueta, String mensagem) {
        Map<String, Object> descritor = Checkpoints.deJson(mensagem);
        if (descritor == null) {
            confirmar(etiqueta);
            return;
        }
        String idTarefa = String.valueOf(descritor.get("id_tarefa"));
        String chaveCheckpoint = "minigrid/checkpoints/" + idTarefa;

        try {
            Map<String, Object> checkpoint = consul.kvLer(chaveCheckpoint);
            Map<String, Object> estadoInicial = null;
            String progressoInicial = "0.00";
            if (checkpoint != null && checkpoint.get("estado") instanceof Map<?, ?> bruto) {
                @SuppressWarnings("unchecked")
                Map<String, Object> estado = (Map<String, Object>) bruto;
                estadoInicial = estado;
                progressoInicial = String.valueOf(checkpoint.getOrDefault("progresso", "0.00"));
                System.out.printf("tarefa %s retomada de %s (escrita por %s em %s)%n",
                        idTarefa, progressoInicial,
                        checkpoint.get("trabalhador"), checkpoint.get("arquitetura"));
            }

            publicar(idTarefa, "em_execucao", progressoInicial, "");

            Map<String, Object> resultado = ExecutorBytecode.executar(
                    String.valueOf(descritor.get("codigo")),
                    String.valueOf(descritor.getOrDefault("ponto_de_entrada", "Tarefa")),
                    entradaDe(descritor),
                    estadoInicial,
                    (estado, progresso) -> salvarCheckpoint(idTarefa, estado, progresso),
                    limiteSegundos);

            // O resultado vai para o KV do Consul, e o que se publica em
            // `detalhe` é uma URI que APONTA para ele.
            //
            // O comentário anterior aqui afirmava gravar "no mesmo lugar e
            // formato do lado Python". Não era verdade, e a diferença era
            // invisível deste lado: o trabalhador Python grava no armazém S3 e
            // publica uma URI `s3://`; este grava no KV e publicava o JSON
            // INTEIRO. O materializador guardava esse JSON no campo
            // `uri_resultado`, e `ObterResultado` o passava ao cliente S3, que
            // levantava `UriInvalida` — exceção fora do `except` do servicer.
            // Resultado: buscar o resultado de QUALQUER tarefa JVM morria com
            // UNKNOWN, e a chave gravada aqui não era lida por ninguém.
            //
            // Este worker não tem cliente S3 de propósito (fala só HTTP com o
            // Consul; carregar um SDK de S3 para gravar 200 bytes de JSON não
            // se paga), então quem passou a conhecer os dois esquemas foi o
            // coordenador.
            String chaveResultado = "minigrid/tarefas/" + idTarefa + "/resultado_jvm";
            consul.kvEscrever(chaveResultado, resultado);
            publicar(idTarefa, "concluida", "1.00", "consul://" + chaveResultado);
            confirmar(etiqueta);
            consul.kvRemover(chaveCheckpoint);
            System.out.printf("tarefa %s concluída%n", idTarefa);

        } catch (Falhas.TarefaFalhou erro) {
            // Falha de código não se resolve reentregando — confirmamos para a
            // tarefa não voltar à fila e morrer em laço. Mesma decisão do
            // lado Python.
            System.err.printf("tarefa %s falhou: %s%n", idTarefa, erro.getMessage());
            publicarSilencioso(idTarefa, "falhou", "0.00", String.valueOf(erro.getMessage()));
            confirmar(etiqueta);
        } catch (Exception erro) {
            System.err.printf("tarefa %s: erro inesperado, devolvendo à fila: %s%n",
                    idTarefa, erro);
            devolver(etiqueta);
        }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> entradaDe(Map<String, Object> descritor) {
        Object entrada = descritor.get("entrada");
        return entrada instanceof Map ? (Map<String, Object>) entrada : new HashMap<>();
    }

    private void salvarCheckpoint(String idTarefa, Map<String, Object> estado, String progresso) {
        try {
            // A MESMA validação do lado Python, imposta aqui. Se só um dos
            // lados validasse, o outro seria o que quebraria a promessa de
            // migração entre arquiteturas.
            Checkpoints.validarNeutro(estado, "estado");
            Map<String, Object> registro = new HashMap<>();
            registro.put("estado", estado);
            registro.put("progresso", progresso);
            registro.put("instante", Instant.now().toString());
            registro.put("trabalhador", id);
            registro.put("arquitetura", arquitetura);
            consul.kvEscrever("minigrid/checkpoints/" + idTarefa, registro);
            publicar(idTarefa, "em_execucao", progresso, "");
        } catch (Falhas.CheckpointNaoNeutro erro) {
            throw erro;
        } catch (Exception erro) {
            throw new Falhas.TarefaFalhou("falha ao salvar checkpoint: " + erro, erro);
        }
    }

    private void publicar(String idTarefa, String estado, String progresso, String detalhe)
            throws Exception {
        Map<String, Object> carga = new HashMap<>();
        carga.put("id_tarefa", idTarefa);
        carga.put("estado", estado);
        carga.put("instante", Instant.now().toString());
        carga.put("progresso", progresso);
        carga.put("trabalhador", id);
        carga.put("arquitetura", arquitetura);
        carga.put("detalhe", detalhe);
        canal.basicPublish(EXCHANGE_EVENTOS, "tarefa." + idTarefa + "." + estado,
                MessageProperties.TEXT_PLAIN,
                Checkpoints.paraJson(carga).getBytes(StandardCharsets.UTF_8));
    }

    private void publicarSilencioso(String id, String estado, String p, String d) {
        try {
            publicar(id, estado, p, d);
        } catch (Exception ignorado) {
            // Evento perdido não muda o destino da tarefa.
        }
    }

    private void confirmar(long etiqueta) {
        try {
            canal.basicAck(etiqueta, false);
        } catch (Exception ignorado) {
            // Canal já fechado: o broker reentrega, que é o comportamento certo.
        }
    }

    private void devolver(long etiqueta) {
        try {
            canal.basicNack(etiqueta, false, true);
        } catch (Exception ignorado) {
            // Idem.
        }
    }

    /** Desligamento ordenado: sai do serviço de nomes e encerra. */
    private void parar() {
        System.out.println("trabalhador JVM encerrando");
        batidas.shutdownNow();
        try {
            consul.desregistrar(id);
        } catch (Exception ignorado) {
            // Encerrando de qualquer forma; o TTL remove o registro.
        }
        try {
            canal.close();
            conexao.close();
        } catch (Exception ignorado) {
            // Idem.
        }
        encerrar.countDown();
    }

    /** Usado só pelo teste, para não precisar de broker. */
    static List<String> filasAtendidas() {
        return List.of(FILA);
    }
}
