package br.minigrid.jvm;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Map;

/**
 * Registro no serviço de nomes, do lado JVM (requisito F).
 *
 * <p>Fala a mesma API HTTP do Consul que o cliente Python, usa as mesmas chaves
 * e o mesmo formato de verificação TTL. O trabalhador JVM aparece no painel ao
 * lado dos conteinerizados, com {@code ambiente=jvm} — é assim que a
 * demonstração mostra dois TIPOS de virtualização coexistindo na mesma grade.
 *
 * <p>Sem biblioteca de Consul: {@code java.net.http} resolve, e uma dependência
 * menos no jar que o script de inicialização monta.
 */
public final class ClienteConsul {
    private final String base;
    private final HttpClient http =
            HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();

    public ClienteConsul(String endereco) {
        this.base = endereco.startsWith("http") ? endereco : "http://" + endereco;
    }

    private HttpResponse<String> enviar(HttpRequest pedido) throws Exception {
        return http.send(pedido, HttpResponse.BodyHandlers.ofString());
    }

    /** Registra o serviço com verificação TTL, igual ao lado Python. */
    public void registrar(String id, Map<String, String> meta, String ttl) throws Exception {
        String corpo = Checkpoints.paraJson(Map.of(
                "Name", "trabalhador",
                "ID", id,
                "Meta", meta,
                "Check", Map.of(
                        "CheckID", "ttl-" + id,
                        "Name", "vida de " + id,
                        "TTL", ttl,
                        // Mínimo imposto pelo Consul neste campo é 1 minuto.
                        "DeregisterCriticalServiceAfter", "1m")));
        enviar(HttpRequest.newBuilder(URI.create(base + "/v1/agent/service/register"))
                .header("Content-Type", "application/json")
                .PUT(HttpRequest.BodyPublishers.ofString(corpo))
                .build());
    }

    /**
     * Afirma que está vivo. Sem isto o serviço fica CRÍTICO e invisível.
     *
     * <p>Uma verificação TTL no Consul nasce crítica: registrar não basta. O
     * lado Python aprendeu isso quebrando dois testes, e a lição vale aqui.
     */
    public void baterCheck(String id) throws Exception {
        enviar(HttpRequest.newBuilder(URI.create(base + "/v1/agent/check/pass/ttl-" + id))
                .PUT(HttpRequest.BodyPublishers.noBody()).build());
    }

    public void desregistrar(String id) throws Exception {
        enviar(HttpRequest.newBuilder(URI.create(base + "/v1/agent/service/deregister/" + id))
                .PUT(HttpRequest.BodyPublishers.noBody()).build());
    }

    public void kvEscrever(String chave, Object valor) throws Exception {
        enviar(HttpRequest.newBuilder(URI.create(base + "/v1/kv/" + chave))
                .PUT(HttpRequest.BodyPublishers.ofString(Checkpoints.paraJson(valor)))
                .build());
    }

    /** Devolve o valor, ou {@code null} se a chave não existe ou está ilegível. */
    public Map<String, Object> kvLer(String chave) throws Exception {
        HttpResponse<String> resposta =
                enviar(HttpRequest.newBuilder(URI.create(base + "/v1/kv/" + chave + "?raw=true"))
                        .GET().build());
        if (resposta.statusCode() != 200) {
            return null;
        }
        return Checkpoints.deJson(resposta.body());
    }

    public void kvRemover(String chave) throws Exception {
        enviar(HttpRequest.newBuilder(URI.create(base + "/v1/kv/" + chave))
                .DELETE().build());
    }
}
