package br.minigrid.jvm;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;

/**
 * Simetria da neutralidade de checkpoint entre a JVM e o Python.
 *
 * <p>A tabela de casos é {@code tests/casos_neutralidade.json}, na raiz do
 * repositório, e é lida também por {@code tests/test_tipos.py}. Dois
 * executores que não se conhecem, obrigados a concordar com a mesma tabela.
 *
 * <p>Por que isto existe: a simetria era "verificada" por um teste Python que
 * lia {@code Checkpoints.java} como TEXTO e procurava as palavras
 * {@code Double} e {@code Float} — que aparecem no Javadoc desta classe. Ele
 * passaria com o corpo de {@code validarNeutro} inteiro apagado, e foi por isso
 * que a divergência do inteiro de 64 bits (Python aceitava, a JVM recusava)
 * conviveu com a suíte verde.
 *
 * <p>Os valores vêm de JSON de propósito. O checkpoint ATRAVESSA como JSON, e
 * um valor que só existe na memória de um dos lados nunca chega ao outro: o que
 * precisa ser simétrico é o julgamento do que de fato viaja. Note em especial
 * que o Jackson devolve {@code BigInteger} acima de 2^63, e é aí que a
 * assimetria morava.
 */
class CheckpointsSimetriaTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    /** Um caso da tabela: o valor como JSON e o veredicto esperado. */
    record Caso(String nome, String valorJson, boolean neutro) {
        @Override
        public String toString() {
            return (neutro ? "neutro: " : "NÃO neutro: ") + nome;
        }
    }

    /**
     * Acha a tabela subindo a partir do diretório de trabalho.
     *
     * <p>O Maven roda com o diretório em {@code worker-jvm/}, mas um IDE pode
     * rodar da raiz. Procurar em vez de fixar o caminho evita um teste que
     * passa num lugar e falha no outro — exatamente o erro que o JAVA_HOME
     * fixo deste projeto já cometeu uma vez.
     */
    private static Path localizarTabela() {
        Path atual = Path.of("").toAbsolutePath();
        for (int i = 0; i < 4 && atual != null; i++) {
            Path candidato = atual.resolve("tests/casos_neutralidade.json");
            if (Files.exists(candidato)) {
                return candidato;
            }
            atual = atual.getParent();
        }
        throw new IllegalStateException(
                "tests/casos_neutralidade.json não encontrado a partir de "
                        + Path.of("").toAbsolutePath()
                        + " — a tabela é a fonte única da simetria e não pode faltar");
    }

    static List<Caso> casos() throws IOException {
        JsonNode raiz = JSON.readTree(Files.readString(localizarTabela()));
        List<Caso> saida = new ArrayList<>();
        for (JsonNode no : raiz.get("casos")) {
            saida.add(
                    new Caso(
                            no.get("nome").asText(),
                            no.get("valor").toString(),
                            no.get("neutro").asBoolean()));
        }
        return saida;
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("casos")
    @DisplayName("o veredicto da JVM bate com a tabela que o Python também lê")
    void veredictoBateComATabela(Caso caso) {
        // `readValue` para Map, que é o caminho real: é assim que
        // Checkpoints.deJson reconstrói um checkpoint vindo do Consul, com as
        // mesmas escolhas de tipo do Jackson (Integer/Long/BigInteger/Double).
        Map<String, Object> valor =
                assertDoesNotThrow(
                        () -> JSON.readValue(caso.valorJson(), Map.class),
                        "o caso não é JSON válido: " + caso.nome());

        if (caso.neutro()) {
            assertDoesNotThrow(
                    () -> Checkpoints.validarNeutro(valor, "estado"),
                    "a JVM recusou um valor que a tabela diz ser neutro — "
                            + "o Python o aceita, então a migração entre runtimes quebraria: "
                            + caso.nome());
        } else {
            assertThrows(
                    Falhas.CheckpointNaoNeutro.class,
                    () -> Checkpoints.validarNeutro(valor, "estado"),
                    "a JVM aceitou um valor que a tabela diz NÃO ser neutro — "
                            + "ele seria gravado aqui e recusado do outro lado: "
                            + caso.nome());
        }
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("casos")
    @DisplayName("o que é neutro sobrevive à ida e volta em JSON")
    void neutroSobreviveAoRoundTrip(Caso caso) throws Exception {
        if (!caso.neutro()) {
            return;
        }
        // A identidade que a proibição de tuple e float existe para garantir:
        // o que se salva é o que se carrega. Se um valor neutro mudasse de
        // forma no round-trip, a promessa seria falsa mesmo com a validação
        // passando.
        @SuppressWarnings("unchecked")
        Map<String, Object> original = JSON.readValue(caso.valorJson(), Map.class);
        Map<String, Object> voltou = Checkpoints.deJson(Checkpoints.paraJson(original));
        assertTrue(
                original.equals(voltou),
                "o valor mudou na ida e volta em JSON: " + original + " -> " + voltou);
    }

    @org.junit.jupiter.api.Test
    @DisplayName("a tabela cobre os dois veredictos")
    void tabelaCobreOsDoisVeredictos() throws IOException {
        List<Caso> todos = casos();
        long neutros = todos.stream().filter(Caso::neutro).count();
        long recusados = todos.size() - neutros;
        // Uma tabela só de casos neutros passaria com a validação desligada,
        // que é o mesmo defeito do teste que esta classe substitui.
        assertTrue(neutros >= 5, "a tabela precisa de pelo menos 5 casos neutros");
        assertTrue(recusados >= 5, "a tabela precisa de pelo menos 5 casos recusados");
        assertFalse(todos.isEmpty());
    }
}
