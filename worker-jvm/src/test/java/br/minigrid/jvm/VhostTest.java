package br.minigrid.jvm;

import static org.junit.jupiter.api.Assertions.assertEquals;

import com.rabbitmq.client.ConnectionFactory;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

/**
 * O vhost vazio que derrubava este worker na EC2.
 *
 * <p>Medido: {@code NOT_ALLOWED - vhost  not found} — com dois espaços, porque
 * o nome estava VAZIO. A URI {@code amqp://u:s@host:5672/} tem caminho vazio,
 * e em AMQP isso é o vhost "", não o padrão "/". O pika normaliza sozinho; o
 * cliente Java não. A MESMA variável de ambiente servia os trabalhadores
 * Python e impedia este de conectar — o requisito G nunca subiu por causa
 * disto.
 */
class VhostTest {

    @Test
    @DisplayName("a URI padrão do projeto de fato produz vhost vazio")
    void uriPadraoProduzVhostVazio() throws Exception {
        // Se isto mudar, a normalização deixa de ser necessária — e é melhor
        // descobrir por um teste do que por um worker que não sobe.
        ConnectionFactory fabrica = new ConnectionFactory();
        fabrica.setUri("amqp://minigrid:minigrid@localhost:5672/");
        assertEquals("", fabrica.getVirtualHost(), "o cliente Java não assume '/' sozinho");
    }

    @Test
    @DisplayName("vhost vazio vira o padrão '/'")
    void vazioViraPadrao() {
        assertEquals("/", WorkerJvm.vhostEfetivo(""));
        assertEquals("/", WorkerJvm.vhostEfetivo(null));
    }

    @Test
    @DisplayName("vhost declarado é preservado")
    void declaradoEPreservado() {
        assertEquals("producao", WorkerJvm.vhostEfetivo("producao"));
        assertEquals("/", WorkerJvm.vhostEfetivo("/"));
    }
}
