# MiniGrid — Relatório Técnico de Implementação

**Disciplina:** Sistemas Distribuídos
**Repositório:** <https://github.com/LeonardoMarcelo/minigrid>
**Data:** 28 de novembro de 2026

---

## Sumário

1. [Interface do middleware e transparências](#1-interface-do-middleware-e-transparências)
2. [Frameworks de comunicação e o motivo de cada escolha](#2-frameworks-de-comunicação-e-o-motivo-de-cada-escolha)
3. [Classificação dos fluxos de comunicação](#3-classificação-dos-fluxos-de-comunicação)
4. [Comparação dos ambientes de virtualização](#4-comparação-dos-ambientes-de-virtualização)
5. [Estratégia de checkpoint e migração](#5-estratégia-de-checkpoint-e-migração)
6. [Configuração da ferramenta de nomeação e coordenação](#6-configuração-da-ferramenta-de-nomeação-e-coordenação)
7. [Bibliotecas técnicas utilizadas](#7-bibliotecas-técnicas-utilizadas)
8. [Limitações assumidas](#8-limitações-assumidas)
9. [Defeitos encontrados durante a implementação](#9-defeitos-encontrados-durante-a-implementação)

---

## 1. Interface do middleware e transparências

### 1.1 A interface

O middleware expõe à aplicação uma fachada com quatro operações, em
`minigrid/middleware/cliente.py`:

```python
class MiniGridCliente:
    def __init__(self, endereco_consul: str, tentativas: int = 5): ...

    def submeter(self, tarefa: Tarefa) -> str: ...  # devolve id, não bloqueia
    def consultar_estado(self, id_tarefa: str) -> Estado: ...
    def obter_resultado(self, id_tarefa: str) -> bytes: ...
    def acompanhar(self, id_tarefa: str) -> Iterator[Evento]: ...
```

O construtor recebe **um** endereço: o do serviço de nomes. Não há parâmetro
para coordenador, para trabalhador, nem para quantidade de nós.

Essa afirmação não é retórica. Há um teste que verifica a assinatura:

```python
def test_a_fachada_nao_recebe_endereco_de_coordenador_nem_de_trabalhador():
    assert set(inspect.signature(MiniGridCliente.__init__).parameters) == {
        "self",
        "endereco_consul",
        "tentativas",
    }
```

E outro que verifica o mesmo na linha de comando, porque uma opção
`--coordenador` desmentiria o relatório:

```python
def test_o_cliente_de_linha_de_comando_nao_oferece_escolher_no():
    ajuda = construir_parser().format_help()
    assert "--coordenador" not in ajuda
    assert "--trabalhador" not in ajuda
```

### 1.2 As transparências oferecidas

| Transparência | Como é obtida | Onde está |
|---|---|---|
| **Acesso** | A mesma chamada `submeter` serve tarefa Python, tarefa JVM e programa legado. O que muda é um campo do objeto `Tarefa`, não a operação. | `cliente.py:submeter` |
| **Localização** | O endereço do coordenador é resolvido no serviço de nomes **em tempo de chamada**, por nome e tag. O endereço do trabalhador não existe: ele não escuta porta alguma, é consumidor de fila. | `descoberta.py:resolver_lider` |
| **Migração** | Uma tarefa que troca de nó mantém o mesmo identificador e o mesmo fluxo de eventos. O cliente observa um evento `migrada` e o progresso continuar. | `consumidor.py:devolver_em_andamento` |
| **Falhas** | Queda de trabalhador vira reentrega pelo broker. Queda ou troca de coordenador vira nova resolução de nome e nova tentativa, **dentro** do middleware. | `cliente.py:_com_retentativa` |
| **Replicação** | A aplicação não sabe que existem duas réplicas de coordenador. | consequência das duas acima |

Nenhum método público da fachada deixa escapar `grpc.RpcError`. Se escapasse, a
aplicação teria de conhecer o transporte, e a camada de middleware não estaria
fazendo o seu trabalho. O que chega à aplicação é `ResolucaoFalhou`, uma exceção
do domínio.

### 1.3 O interceptador

O enunciado pede "pelo menos um interceptador, que capture **todas** as chamadas
para registrar tempo de resposta e origem". Duas palavras definem o desenho.

**Todas** significa que a captura está na fronteira do gRPC, não espalhada
método por método. Um método novo no `.proto` passa a ser medido sem ninguém
lembrar de instrumentá-lo. É isso que diferencia um interceptador de um
decorador aplicado à mão, e é o conceito de middleware adaptável que o enunciado
quer exercitar: comportamento transversal acrescentado sem tocar na lógica.

**Origem** vem de `context.peer()`. Em um sistema distribuído, "quanto tempo
levou" sem "para quem" é metade da informação.

Há interceptador nos dois lados, e os números são diferentes de propósito: o
servidor mede o processamento, o cliente mede processamento mais rede. A
diferença é o custo da distribuição, e o painel mostra as duas colunas.

Uma chamada que **falha** também é registrada, com o código de status. Um
interceptador que só registrasse sucesso mediria o sistema quando ele está bem,
que é justamente quando ninguém precisa de medição.

### 1.4 O wrapper do programa legado

O programa é o `convert` do ImageMagick: existe há três décadas, não foi escrito
por nós, não é modificado. O wrapper traduz três coisas, e é por isso que é
adaptação de middleware e não um `subprocess.run` enfeitado:

- **A interface.** O ImageMagick fala argumentos de linha de comando, código de
  saída e bytes em `stderr`. O MiniGrid fala dicionário de parâmetros e objeto
  de resultado.
- **O nome do binário.** O ImageMagick 7 renomeou `convert` para `magick`, e o 6
  só tem `convert`. O contêiner Debian traz um, o macOS do desenvolvimento traz
  o outro. Quem resolve é o wrapper, na inicialização.
- **O modo de falhar.** Binário ausente vira `ProgramaIndisponivel`, tempo
  estourado vira `TarefaExcedeuTempo` — as **mesmas** exceções de domínio que uma
  tarefa Python nativa levanta.

Os argumentos vão como **lista**, nunca por shell: não há interpolação, então um
nome de arquivo com espaço ou ponto-e-vírgula é só um nome de arquivo.

O serviço é anunciado em `minigrid/catalogo/imagem-convert` com os **mesmos
campos** dos serviços nativos. É isso que sustenta a afirmação de que o programa
legado é "tratado como um serviço como qualquer outro": não há dois formatos de
registro, há um só.

---

## 2. Frameworks de comunicação e o motivo de cada escolha

### 2.1 Cliente ↔ coordenador: gRPC

**Como a interface foi definida.** Em IDL, no arquivo `api/minigrid.proto`:

```protobuf
service MiniGrid {
  rpc Submeter(PedidoSubmissao)      returns (RespostaSubmissao);   // assíncrona
  rpc ConsultarEstado(Identificador) returns (EstadoTarefa);        // síncrona
  rpc ObterResultado(Identificador)  returns (ResultadoTarefa);     // síncrona
  rpc Acompanhar(Identificador)      returns (stream EventoTarefa); // notificação
  rpc ListarTrabalhadores(Vazio)     returns (ListaTrabalhadores);  // painel
}
```

Os stubs de cliente e servidor são **gerados** por `grpcio-tools` a partir desse
arquivo (`./scripts/gerar-stubs.sh`). O código gerado não é versionado: o
contrato versionado é o `.proto`, e código gerado no git só rende conflito de
merge sem informação.

**Como o framework trata o empacotamento dos parâmetros.** Por Protocol Buffers:
codificação binária em que cada campo é identificado por **número**, e não por
nome. Três consequências práticas:

- O tamanho na rede é uma fração do equivalente em JSON — não há nomes de campo
  repetidos em cada mensagem.
- Compatibilidade para frente e para trás sem renegociar contrato: acrescentar um
  campo novo não quebra um cliente antigo, que simplesmente o ignora.
- O empacotamento é gerado, não escrito à mão, então não há como cliente e
  servidor discordarem sobre o formato.

O transporte é HTTP/2 sobre TCP, com várias chamadas multiplexadas em uma conexão.

**Por que gRPC e não REST.** O fator decisivo foi o requisito de notificação
assíncrona. `Acompanhar` é um *server-streaming*: o servidor empurra cada mudança
de estado e encerra o fluxo no estado terminal. Com REST seria preciso inventar
consulta em laço — que desperdiça chamadas e tem latência igual ao intervalo — ou
construir SSE e WebSocket à mão, reimplementando o que o gRPC já traz. A
declaração em IDL, de graça, foi o segundo motivo.

**A operação assíncrona** é `Submeter`: publica na fila e devolve o identificador
sem esperar a execução. O cliente recebe o id em milissegundos para uma tarefa
que pode levar minutos.

### 2.2 Distribuição aos trabalhadores: RabbitMQ

Duas topologias, com propriedades **opostas** de propósito.

**Filas de trabalho** — exchange `minigrid.tarefas`, tipo `direct`. Filas
`durable`, mensagens `delivery_mode=2`, publicação com *publisher confirms*,
consumo com `prefetch=1` e confirmação manual.

A consequência é o desacoplamento no tempo que o enunciado pede, e ela é
verificável:

```python
def test_tarefa_publicada_sem_nenhum_consumidor_espera_na_fila(canal):
    publicar_tarefa(canal, descritor_qualquer(id_tarefa="espera"))
    fila = canal.queue_declare(..., passive=True)
    assert fila.method.message_count == 1
```

Submeter uma tarefa com afinidade `arm64` enquanto a EC2 Graviton está desligada
deixa a mensagem **esperando na fila**. Ao ligar a instância, ela é consumida.

A chave de roteamento é `<runtime>.<afinidade>`, e há uma fila para **cada**
combinação — nove no total. O documento de design previa quatro, só com
`qualquer` e `arm64`. O produto completo foi declarado porque uma exchange
`direct` **descarta em silêncio** a mensagem cuja chave não tem fila: uma tarefa
com afinidade `amd64` seria aceita, o cliente receberia um identificador, e ela
nunca rodaria. Fila vazia não custa nada.

Publicação de tarefa é `mandatory` e levanta `FalhaDePublicacao` em três casos:
sem confirmação, recusada, ou **sem fila de destino**. O terceiro é o que
`mandatory` acrescenta — confirmação do broker significa "eu recebi", não "eu
roteei".

**Exchange de eventos** — `minigrid.eventos`, tipo `topic`, chave
`tarefa.<id>.<estado>`, com os cinco estados do enunciado: `recebida`,
`em_execucao`, `concluida`, `migrada`, `falhou`.

Assinantes, cada um com fila exclusiva e `auto_delete`: os dois coordenadores
(que materializam o estado no KV), o painel, e cada fluxo `Acompanhar` aberto por
um cliente. Vários clientes podem acompanhar a mesma tarefa simultaneamente —
que é o ponto do modelo.

A exchange de eventos **não** é durável e a publicação **não** é `mandatory`.
Perder um evento de progresso porque ninguém estava ouvindo é normal; perder uma
tarefa não é. A durabilidade do estado está no KV do Consul, escrito pelos
coordenadores a partir desta mesma exchange.

### 2.3 Nomeação e coordenação: Consul

Escolhido porque resolve **duas** necessidades com a mesma ferramenta: registro
de serviços com verificação de saúde, e eleição de líder por sessão e lock. O
etcd tem as duas primitivas mas não tem interface web, o que importa para a
demonstração; o ZooKeeper exigiria bem mais código de receita.

O cliente fala a API HTTP diretamente (`requests`), sem biblioteca de Consul.
Três motivos: a API é simples, uma dependência menos, e o fluxo pode ser
classificado honestamente como HTTP/REST na tabela da seção 3.

---

## 3. Classificação dos fluxos de comunicação

Todos os fluxos do sistema, classificados quanto a sincronismo, persistência e
granularidade.

| # | Fluxo | Tecnologia | Sincronismo | Persistência | Granularidade |
|---|---|---|---|---|---|
| 1 | cliente → coordenador: `Submeter` | gRPC unário | **assíncrona** — devolve o id sem esperar execução | transiente | discreta |
| 2 | cliente → coordenador: `ConsultarEstado` | gRPC unário | síncrona, bloqueante | transiente | discreta |
| 3 | cliente → coordenador: `ObterResultado` | gRPC unário | síncrona, bloqueante | transiente | discreta |
| 4 | coordenador → cliente: `Acompanhar` | gRPC server-streaming | assíncrona | transiente | **fluxo** |
| 5 | coordenador → fila de tarefas | AMQP, fila `durable` | assíncrona | **persistente** | discreta |
| 6 | fila → trabalhador | AMQP, `prefetch=1`, ack manual | assíncrona | **persistente** | discreta |
| 7 | trabalhador → exchange de eventos | AMQP topic, publicação/assinatura | assíncrona | transiente (por decisão) | discreta |
| 8 | exchange → painel | AMQP, assinatura | assíncrona | transiente | **fluxo** |
| 9 | painel → navegador | SSE sobre HTTP | assíncrona | transiente | **fluxo** |
| 10 | trabalhador → armazém de blobs | HTTP / S3 | síncrona | **persistente** | fluxo (bytes) |
| 11 | trabalhador → Consul KV (checkpoint) | HTTP | síncrona | **persistente** | discreta |
| 12 | trabalhador → Consul (registro, TTL) | HTTP | síncrona | persistente enquanto a sessão vive | discreta |
| 13 | coordenador ↔ Consul (lock de liderança) | HTTP, *blocking query* | síncrona, **bloqueante de propósito** | **persistente** | discreta |
| 14 | coordenador → Consul KV (estado da tarefa) | HTTP | síncrona | **persistente** | discreta |
| 15 | wrapper → ImageMagick | pipe POSIX | síncrona | transiente | fluxo (bytes) |

Três observações que a tabela sozinha não diz:

**O fluxo 13 é bloqueante por desenho, não por descuido.** A réplica em standby
fica parada em uma consulta bloqueante do Consul sobre a chave de liderança. Não
é laço de polling: o Consul só responde quando algo muda. É o que permite o
standby reagir em segundos à liberação do lock.

**A assimetria de persistência entre os fluxos 5–6 e 7 é a decisão central do
requisito C.** O que não pode se perder é o trabalho; o que pode se perder é a
notícia sobre o trabalho. A verdade durável vive no KV (fluxo 14).

**O fluxo 1 é assíncrono apesar de ser um RPC unário.** A assincronia não está no
transporte, está na semântica: o coordenador publica e responde, sem esperar
execução. É o que o enunciado pede em "o cliente recebe um identificador da
tarefa e é notificado quando o resultado estiver pronto".

---

## 4. Comparação dos ambientes de virtualização

O enunciado pede para indicar **qual interface cada ambiente está imitando** e
comparar **custo de inicialização e isolamento**. A interface é argumento; o
custo é medição, e sai de `./scripts/medir-ambientes.sh`.

### 4.1 Que interface cada um imita

| Ambiente | Interface imitada | O que isso significa na prática |
|---|---|---|
| **Contêiner Docker** | as **chamadas de sistema do Linux** | Não emula nada. Usa o kernel do hospedeiro e apenas restringe a visão dos recursos, por namespaces (`pid`, `net`, `mnt`, `uts`, `ipc`) e cgroups v2. Um binário x86 não roda num contêiner ARM. |
| **JVM** | um **conjunto de instruções abstrato** (bytecode) mais a biblioteca padrão | O mesmo `.jar` roda em `x86_64` e `aarch64` sem recompilar. É a diferença que torna a migração entre arquiteturas trivial neste runtime. |
| **Contêiner sob QEMU** | o **conjunto de instruções** da outra arquitetura | Tradução binária instrução a instrução, sobre o mesmo isolamento de contêiner. |

### 4.2 Medição

Mediana de três execuções da mesma tarefa determinística (contar primos abaixo de
60.000), medindo inicialização **mais** execução — porque é o que o usuário
espera. Host de medição: Apple Silicon, `arm64`.

| Ambiente | Interface imitada | Tempo total (s) | Isolamento |
|---|---|---|---|
| Contêiner Docker, `arm64` **nativo** | chamadas de sistema do Linux | **0,253** | namespaces + cgroups; kernel compartilhado |
| Contêiner Docker, `x86_64` **sob QEMU** | conjunto de instruções x86-64 | **0,341** | idem, mais tradução binária |
| **JVM** no host | bytecode JVM + biblioteca padrão | **0,032** | ClassLoader e teto de heap; compartilha SO e sistema de arquivos |
| Contêiner, `aarch64` nativo (Graviton) | chamadas de sistema do Linux | medir na EC2-B | namespaces + cgroups |

### 4.3 O que os números dizem

**A JVM é a mais rápida, e isso não contradiz a teoria.** Ela não cria namespace,
não monta sistema de arquivos em camadas e não configura rede — só carrega
classes em um processo que já existe. Em troca, oferece o **isolamento mais
fraco** dos três: um `ClassLoader` e um teto de heap. A tarefa JVM vê o sistema
de arquivos inteiro do host, e o limite de tempo depende de a tarefa respeitar a
interrupção, porque a JVM não oferece parada forçada de thread.

**O contêiner paga ~0,25 s por um isolamento qualitativamente diferente.** O
processo tem a própria visão de PIDs, rede e sistema de arquivos, e tetos de CPU,
memória e número de processos impostos pelo kernel. Esse custo é o preço de poder
executar código recebido pela rede.

**A emulação custa ~35% a mais, e o custo é da TRADUÇÃO, não da arquitetura.** Em
um host `arm64` quem paga é o `x86_64`; na EC2 x86 a relação se inverte. É por
isso que este projeto escolheu Graviton em vez de QEMU: a heterogeneidade real
saiu mais rápida **e mais barata** (US$ 0,0168/h contra US$ 0,0416/h do x86
equivalente) do que a emulada.

> A diferença de 35% é modesta porque a tarefa é curta. Em trabalho longo o fator
> de tradução aparece inteiro.

---

## 5. Estratégia de checkpoint e migração

### 5.1 Mobilidade fraca

A tarefa chega ao trabalhador como **código acompanhado dos dados**:

```json
{
  "id_tarefa": "a3f91c20b7e4",
  "runtime": "python | jvm | legado",
  "afinidade": "qualquer | amd64 | arm64",
  "codigo": "<fonte Python, ou .jar em base64>",
  "ponto_de_entrada": "executar",
  "entrada": { "amostras": 4000000, "semente": 7 },
  "tentativas": 0
}
```

O trabalhador recebe, instancia e executa no seu ambiente virtual. **Nada de
estado de execução viaja** — só código, dados e o último checkpoint. É isso que
caracteriza mobilidade fraca.

No lado Python o código é gravado em arquivo temporário e carregado como módulo
por `importlib`. Poderia ser compilado direto em um dicionário, mas o módulo real
rende duas coisas: o traceback de uma tarefa que falha aponta **arquivo e linha**
em vez de `<string>`, e o caminho fica simétrico ao do worker JVM, que grava o
`.jar` e o carrega com um `URLClassLoader` próprio. Dois ambientes, o mesmo gesto.

### 5.2 A disciplina que torna a migração possível

Esta é a parte mais importante da seção.

O estado do checkpoint é **JSON textual e opaco ao middleware**. Nada dependente
de representação de máquina entra nele. Especificamente, estão **proibidos**:

- serialização binária nativa da linguagem (tanto a do Python quanto a de objetos
  Java);
- ponteiros e descritores de arquivo;
- **ponto flutuante** — número fracionário entra como string decimal;
- qualquer coisa sensível a ordem de bytes ou tamanho de palavra;
- `tuple`, por um motivo diferente: JSON não tem tupla, então uma tupla salva
  voltaria como lista, e o checkpoint deixaria de valer a identidade "o que salvei
  é o que carrego".

A regra é **imposta por código**, não combinada por convenção. `validar_neutro`
em `minigrid/tipos.py` percorre a estrutura em profundidade e recusa o que não
atravessa, nomeando o caminho exato do valor ofensor. A validação acontece na
**escrita**, nunca na leitura: validar ao ler seria tarde, o dado ruim já estaria
gravado e quem o escreveu já teria ido embora.

E a regra é imposta **dos dois lados**. `Checkpoints.validarNeutro` no worker JVM
recusa `Double` e `Float` exatamente como o Python. A simetria é o que importa: se
só um dos lados validasse, o outro seria o que quebraria a promessa.

O progresso tem **duas representações, de propósito**: string decimal de duas
casas no checkpoint (por neutralidade, e porque o formato fixo torna a comparação
lexicográfica correta), e `double` nas mensagens protobuf, usado só para exibição.

### 5.3 Os três gatilhos

| | Gatilho | Mecanismo | Quem publica `migrada` |
|---|---|---|---|
| 1 | **Desligamento ordenado** (`SIGTERM`) | O trabalhador cancela o consumo, publica `migrada` e devolve a mensagem com `nack(requeue=true)`. | o próprio trabalhador |
| 2 | **Morte abrupta** (`docker kill`) | Não há código para isso, e é o ponto: o canal AMQP cai com o processo e o broker reenfileira a mensagem não confirmada sozinho. | o **vigia** do coordenador líder |
| 3 | **Sobrecarga** | O detector é consultado entre blocos; acima do limiar a tarefa é devolvida com o checkpoint. | o próprio trabalhador |

**A ordem no gatilho 1 é o conteúdo do método**, e inverter duas linhas quebra a
migração sem quebrar nenhum teste óbvio:

```python
def parar(self, devolver: bool = True) -> None:
    mensageria.cancelar_consumo(self._canal, self._etiquetas)  # PRIMEIRO
    self._etiquetas = []
    if devolver:
        self.devolver_em_andamento("desligamento ordenado do trabalhador")
    self._parar.set()
```

Enquanto o consumo está ligado, o nó continua sendo **destino de reentrega**. Ele
devolveria a tarefa e o broker a entregaria de volta a ele mesmo, ainda que
morrendo — e a migração para outro trabalhador não aconteceria.

**O gatilho 3 precisa de um detalhe de linguagem.** `PedidoDeMigracao` é levantado
dentro do `salvar` que a tarefa chama, atravessa o quadro da tarefa, e passa pelo
executor no caminho de volta. O executor converte qualquer exceção desconhecida em
`TarefaFalhou` — então o pedido de migração chegava disfarçado de falha, e a
tarefa era marcada `falhou` com a mensagem **confirmada** em vez de devolvida. Ela
morria. A correção foi tornar `PedidoDeMigracao` exceção de domínio e o executor
repassá-la explicitamente: controle de fluxo não pode se misturar com falha.

**O detector de sobrecarga tem uma armadilha de contêiner.** `os.getloadavg()`
devolve a carga do **host**, não do contêiner — o cgroup limita a CPU recebida,
mas não isola a métrica. O divisor usado é o número de CPUs que o cgroup permite,
lido de `/sys/fs/cgroup/cpu.max`. Sem isso, um contêiner com 0,5 CPU em um host de
8 núcleos nunca se consideraria sobrecarregado.

### 5.4 Migração entre ambientes heterogêneos

**Entre arquiteturas, dentro do mesmo runtime:** transparente. O checkpoint é
neutro, e um escrito em `aarch64` é retomado em `x86_64` sem conversão. Verificado
em contêineres de plataformas diferentes, com uma guarda contra falso positivo —
um teste falha se as duas execuções caírem na mesma arquitetura, em vez de passar
sem provar nada.

**Entre runtimes diferentes:** depende do algoritmo. Uma tarefa que **conta
primos** migra de Python para JVM sem alterar o resultado, porque a contagem é
determinística independentemente da implementação. Uma que **sorteia** não:
`java.util.Random` e o Mersenne Twister do Python são geradores diferentes, e
nenhuma disciplina de serialização conserta isso. Esta limitação é informação,
não defeito, e está declarada no código da tarefa de exemplo Java.

### 5.5 Recursos locais reestabelecidos no destino

O enunciado pede explicitamente esta lista. Nada abaixo atravessa a migração:

| Recurso | Como é reestabelecido |
|---|---|
| Diretório temporário de trabalho | recriado por `tempfile.mkdtemp` no nó de destino |
| Código da tarefa | vem na própria mensagem; regravado e recarregado |
| Dados de entrada grandes | **rebaixados do armazém** pela URI do descritor — é por isso que entrada grande não viaja na mensagem |
| Conexão e canal AMQP | novos, do trabalhador de destino |
| Sessão Consul e verificação TTL | do trabalhador de destino, nunca herdadas |
| `.jar` da tarefa (runtime JVM) | recarregado em um `URLClassLoader` novo |
| Arquivo parcial do `convert` | **descartado**; o lote recomeça do último arquivo confirmado no checkpoint |

A última linha é o caso em que o requisito encosta no mundo real: um arquivo cujo
`magick` foi interrompido no meio existe em disco, tem tamanho maior que zero, e
está incompleto. Ele não entra na lista de `feitos`, então é refeito do início — e
o nome só entra no checkpoint **depois** do código de saída zero.

### 5.6 Idempotência

O resultado é escrito em `s3://minigrid/resultados/<id_tarefa>`, caminho fixo
derivado **só** do identificador. A garantia não vem de deduplicação: vem de a
segunda execução ser uma sobrescrita. É por isso que o sistema tolera a entrega
"ao menos uma vez" do broker sem precisar de registro de mensagens vistas.

Complementando: um trabalhador que já **devolveu** a tarefa não declara que a
concluiu. Sem essa guarda, o nó que recebeu `SIGTERM` seguia calculando até o fim
e publicava `concluida` — dois eventos de conclusão para a mesma tarefa, um
assinado por quem desistiu dela.

---

## 6. Configuração da ferramenta de nomeação e coordenação

### 6.1 Estrutura de chaves

```
minigrid/
  lider                        lock de liderança (sessão, Behavior=release)
  lider/endereco               {"endereco": "coordenador-1:50051"}
  tarefas/<id>/estado          {estado, progresso, trabalhador, arquitetura, detalhe}
  tarefas/<id>/metadados       {runtime, afinidade, tentativas, uri_resultado}
  checkpoints/<id>             {estado, progresso, instante, trabalhador, arquitetura}
  catalogo/<servico>           {nome, tipo, interface, disponivel}
```

### 6.2 Registro de trabalhadores

Nenhum trabalhador tem endereço fixo — na verdade, **nenhum escuta porta
alguma**: todos são consumidores AMQP. O registro existe para visibilidade e
escalonamento, não para que alguém o chame. Essa ausência de endereço não é
economia de código: é a transparência de localização levada ao limite, porque não
há endereço para o cliente conhecer.

```json
PUT /v1/agent/service/register
{
  "Name": "trabalhador",
  "ID": "trabalhador-<hostname>-<arquitetura>",
  "Meta": { "arquitetura": "aarch64", "ambiente": "conteiner",
            "runtimes": "python,legado", "cpus": "2", "memoria_mb": "512" },
  "Check": { "CheckID": "ttl-<ID>", "TTL": "15s",
             "DeregisterCriticalServiceAfter": "1m" }
}
```

**Tempo de expiração:** TTL de 15 s, com batida a cada 5 s — um terço do TTL. Duas
batidas podem se perder e o nó continua saudável; bater exatamente no TTL faria
qualquer atraso de rede virar falso positivo de morte.

`DeregisterCriticalServiceAfter` é fixo em `1m` e não derivado do TTL: o Consul
impõe mínimo de 1 minuto neste campo, e derivá-lo de um TTL curto faz o registro
ser **recusado**.

**Uma armadilha que custou dois testes.** Uma verificação TTL no Consul nasce
`critical`, não `passing`. Registrar não basta: sem a primeira batida, o serviço é
filtrado por `?passing=true`. Um coordenador que tomasse o lock, ganhasse a tag
`lider` e esquecesse de bater ficaria **invisível ao cliente** — um líder eleito
que nenhum cliente acha, o que é pior que nenhum líder, porque o lock está tomado
e o standby não assume. Há um teste nomeado para essa armadilha não voltar.

### 6.3 Como a eleição foi configurada

```
Sessão:   TTL = 10s   Behavior = release   LockDelay = 2s
Chave:    minigrid/lider
```

O mecanismo, e por que é suficiente:

1. Cada réplica cria uma sessão com TTL.
2. As duas tentam `PUT /v1/kv/minigrid/lider?acquire=<sessao>`. A operação é
   **atômica** no Consul: no máximo uma sessão detém a chave. Não há "verificar e
   depois escrever" em nenhum lugar do código — essa sequência seria uma corrida,
   e duas réplicas acabariam líderes ao mesmo tempo.
3. Quem ganha grava o próprio endereço, acrescenta a tag `lider` ao registro,
   **bate no check**, e renova a sessão a cada TTL/3.
4. Quem perde fica em uma **consulta bloqueante** sobre a chave.
5. Quando o líder morre, ele não avisa ninguém — não teria como, se a morte foi
   abrupta. A sessão deixa de ser renovada, expira, e o Consul libera o lock.

`Behavior=release` é o que transforma sessão expirada em **lock liberado**, em vez
de chave apagada. Com `delete`, o líder morto levaria o valor embora e o standby
não teria o que ler.

Perder a sessão é informação que chega pela **renovação falhando**, não por
evento. Um líder que ignorasse uma renovação recusada continuaria se achando líder
enquanto outro já assumiu — o clássico líder zumbi.

### 6.4 O prazo de failover, medido

O documento de design prometia "no máximo 15 s (TTL) + 5 s (LockDelay) = 20 s".
**O número estava errado**, e a medição mostrou por quê: o Consul **não** invalida
uma sessão no TTL exato — ele aplica até o **dobro** do TTL como margem de
segurança, e só então começa a contar o `LockDelay`.

Decomposição medida, com TTL de 10 s e `LockDelay` de 2 s:

| Marco | Tempo |
|---|---|
| Consul **libera** o lock | 20,1 s (= 2 × TTL) |
| Nova sessão **adquire** | 22,2 s (+ LockDelay) |
| **Failover ponta a ponta na eleição real** | **25,5 s** |

A primeira versão do laço de disputa levava **33,8 s**: depois de o lock ser
liberado, a aquisição ainda falhava por causa do `LockDelay`, e a consulta
bloqueante seguinte esperava sua janela inteira de 10 s antes de tentar de novo.
Encurtar essa janela para 2 s eliminou os ~8 s desperdiçados.

O teste `test_standby_assume_quando_o_lider_cai` falha se o failover passar de
30 s, e imprime o valor medido a cada execução.

**Desligamento ordenado é outra história:** o coordenador que sai libera o lock
explicitamente e o standby assume em segundos, sem pagar TTL. Há um teste com TTL
de 30 s que prova exatamente isso.

### 6.5 Por que o estado das tarefas vive no KV

Porque é o que faz a eleição ser **útil** em vez de apenas formal. As **duas**
réplicas assinam a exchange de eventos e materializam o estado no KV, inclusive a
que não é líder. Quando o standby assume, ele já tem todo o estado na mão e
continua de onde o anterior parou. Se só o líder escrevesse, o novo líder
acordaria cego e as tarefas em andamento ficariam órfãs.

---

## 7. Bibliotecas técnicas utilizadas

| Biblioteca | Versão | Papel |
|---|---|---|
| Python | 3.12 | cliente, middleware, coordenador, trabalhador, painel |
| `grpcio`, `grpcio-tools` | 1.68+ | RPC e geração de stubs (requisito B) |
| `protobuf` | 5.28+ | empacotamento dos parâmetros |
| `pika` | 1.5 | AMQP — ver nota abaixo |
| `requests` | 2.32+ | API HTTP do Consul |
| `boto3`, `botocore` | 1.35+ | armazém compatível com S3 |
| `fastapi`, `uvicorn`, `sse-starlette` | — | painel com fluxo de eventos |
| `pytest`, `pytest-timeout` | 8.3+ | 225 testes, maioria de integração |
| `ruff` | 0.8+ | lint e formatação |
| Java | 21 | trabalhador em máquina virtual de processo |
| `amqp-client` (RabbitMQ) | 5.21 | AMQP no lado JVM |
| `jackson-databind` | 2.17 | JSON no lado JVM |
| `junit-jupiter` | 5.10 | 54 testes Java, dos quais 41 verificam a simetria com o Python |
| Consul | 1.19 | serviço de nomes, eleição, KV |
| RabbitMQ | 3.13 | mensageria |
| `rclone serve s3` | — | armazém de blobs |
| Terraform | 1.17.2 | infraestrutura |
| ImageMagick | 6 ou 7 | o programa legado encapsulado |

**Nota sobre `pika`.** O sistema usa `pika.Connection`, não `BlockingConnection`.
O motivo é específico deste projeto: o trabalhador computa tarefas de milhões de
iterações **na mesma thread** em que recebeu a mensagem. Com a conexão bloqueante,
os heartbeats param durante a computação, o broker considera a conexão morta e
reenfileira a tarefa — e a demonstração mostraria uma "migração" que era, na
verdade, um defeito nosso. Com o IOLoop em thread própria, os heartbeats seguem
fluindo enquanto a tarefa calcula.

Consequência disso na arquitetura: as entregas AMQP chegam na thread do IOLoop,
que precisa devolver o controle rápido, então ela apenas **enfileira** a tarefa e
a thread principal a executa. A segunda restrição aponta para o mesmo desenho: o
limite de tempo usa `SIGALRM`, que o Python só entrega à thread principal.

**Nota sobre o armazém de blobs.** O documento de design escolheu MinIO. Em
28/11/2026 o repositório `minio/minio` já não existe no Docker Hub (404) e o
`quay.io/minio/minio` responde 401 — nenhuma tag, nem antiga, resolve. Foram
avaliados SeaweedFS (~700 MB, configuração zero) e Garage (27 MB, mas exige
layout, chave e balde antes de aceitar escrita, e a imagem é distroless, sem shell
para rodar o init). Escolhido `rclone serve s3`: 125 MB, amd64 e arm64, sobe
usável em um comando.

A consequência de design que ficou é mais valiosa que a escolha: o código fala S3
por `boto3` com `endpoint_url` configurável, então trocar de armazém — ou apontar
para o S3 real da AWS — é mudança de variável de ambiente.

---

## 8. Limitações assumidas

Declaradas aqui em vez de escondidas.

**O serviço de nomes é um ponto único de falha.** O Consul roda como servidor
único. O requisito F pede réplicas do **coordenador**, não do serviço de nomes, e
o crédito disponível não cobriria um cluster de três nós. Se o Consul cai, o
sistema para: ninguém elege, ninguém resolve nome, ninguém grava checkpoint. Um
cluster de três servidores seria a correção, e o código do cliente não mudaria.

**A migração de contêiner ou VM inteira (o bônus) não foi feita.** O motivo é
técnico, não de prazo: **CRIU não migra entre arquiteturas diferentes de
processador**, que é justamente a dimensão que este projeto escolheu demonstrar.
Congelar um processo `aarch64` e restaurá-lo em `x86_64` é impossível — o conteúdo
dos registradores e a pilha não têm tradução. O bônus e a demonstração escolhida
são mutuamente exclusivos.

**O executor roda código recebido pela rede.** Isto **é** o requisito de
mobilidade fraca, não um descuido. A fronteira de isolamento do sistema não é o
interpretador — é o contêiner, com limites de CPU (0,5), memória (512 MB) e número
de processos (128) declarados no `docker-compose.yml`, mais o limite de tempo do
executor. Um MiniGrid que se recusasse a executar código enviado não cumpriria o
enunciado. O que **não** há é defesa contra código malicioso determinado: uma
tarefa que invoque o sistema operacional consegue fazê-lo, limitada ao contêiner e
ao usuário sem privilégio com que ele roda.

**Não há TLS, autenticação nem autorização.** A rede é fechada por Security Group,
com as interfaces de inspeção abertas apenas a uma lista de IPs. As interfaces do
Consul e do RabbitMQ não têm autenticação configurada, e é por isso que
`0.0.0.0/0` é recusado por validação do Terraform.

**O limite de tempo no lado JVM é mais fraco que no Python.** A JVM não oferece
parada forçada de thread (o método que fazia isso foi removido da linguagem
justamente porque deixava estado inconsistente), então a tarefa é **interrompida**
e precisa cooperar. Uma tarefa JVM que ignore a interrupção roda até o processo
sair. No Python, o `SIGALRM` interrompe o interpretador no próximo bytecode.

**`rclone serve s3` não implementa upload multipart completo.** Os objetos deste
sistema são pequenos (imagens e JSON), então não encosta no limite. Se encostar,
`S3_ENDPOINT` vazio aponta para o S3 real da AWS.

### Sobre a leitura do requisito G

O requisito G pede "um **único** arquivo `docker-compose.yml`, ao executar
`docker compose up`". Existe um arquivo, e só um — há verificação no CI que falha
se aparecer um segundo.

Como o sistema roda em dois hosts de arquiteturas diferentes, o mesmo arquivo
serve aos dois por meio de **profiles**:

```bash
docker compose up -d                  # EC2-A: o núcleo inteiro
docker compose --profile arm up -d    # EC2-B: o trabalhador aarch64
docker compose --profile local up -d  # desenvolvimento: + arquitetura emulada
```

Esta é uma interpretação, e vale dizer qual era a alternativa: um único host com
ARM emulado por QEMU cumpriria o requisito ao pé da letra — um arquivo, um
comando, uma máquina — e o enunciado cita "ARM emulado" como exemplo válido. Foi
descartada porque "nós trabalhadores heterogêneos" ficaria fraco com tudo na mesma
máquina, no mesmo kernel, no mesmo hardware. A emulação permanece disponível no
profile `local`, e é a terceira linha da tabela da seção 4.

---

## 9. Defeitos encontrados durante a implementação

Esta seção existe porque três deles eram invisíveis às cenas que o enunciado pede
no vídeo, e documentá-los é mais honesto que apresentar o sistema como se tivesse
nascido correto.

**1. O gatilho de sobrecarga nunca funcionou.** `PedidoDeMigracao` atravessava o
quadro da tarefa e o executor o convertia em `TarefaFalhou`. A tarefa era marcada
`falhou`, a mensagem **confirmada** em vez de devolvida, e a tarefa morria. Seis
testes caíram por isso. Correção: exceção de domínio, repassada explicitamente.

**2. O desligamento ordenado não migrava para outro nó.** `parar()` publicava
`migrada` e devolvia a mensagem **sem cancelar o consumo antes**, então o broker a
entregava de volta ao próprio nó que estava morrendo.

**3. Um nó que devolveu a tarefa declarava que a concluiu.** Nada interrompia o
cálculo em curso: ele seguia até o fim e publicava `concluida`. Dois eventos de
conclusão para a mesma tarefa, um assinado por quem desistiu dela. Descoberto por
teste intermitente.

**4. `ConsultarEstado` negava tarefa recém-aceita.** O estado era gravado só pelo
materializador, que é assíncrono — havia uma janela em que o cliente tinha o
identificador na mão e o sistema respondia `NOT_FOUND`. `Submeter` passou a gravar
`recebida` de forma síncrona.

**5. O interceptador anulava o streaming.** Ele materializava o gerador com
`list()` para poder medir a chamada inteira. O cliente não receberia evento nenhum
até o fluxo **terminar** — `Acompanhar` deixava de acompanhar — e pendurava para
sempre quando o estado terminal não chegava.

**6. O número de failover da seção 6.4 estava errado** por ignorar a margem do
Consul, como já descrito.

### Lacunas encontradas na revisão final

Uma revisão sistemática, feita depois de o sistema estar "pronto", comparou o
que este relatório AFIRMA com o que o código faz. Sete divergências:

**7. O trabalhador nunca baixava a entrada do armazém.** A seção 5.5 afirmava
que dados de entrada grandes são "rebaixados do armazém pela URI", e isso
simplesmente não existia no código — o armazém só era usado para gravar
resultado. Implementado em `consumidor.py:_resolver_entrada`, com teste.

**8. A imagem do trabalhador não construía no CI.** O `Dockerfile.trabalhador`
fixava `FROM minigrid-base:local`, uma tag que só existe na máquina de quem
roda o compose. O workflow passava a base por `--build-arg`, que o Dockerfile
ignorava. A falha apareceria na publicação, longe da causa. Base agora é `ARG`.

**9. A aba de chamadas interceptadas do painel ficaria SEMPRE vazia.** O painel
é um processo separado do coordenador, e o registro em memória do
interceptador é invisível para ele. O endpoint respondia 200 com lista vazia, e
nada indicava que o requisito A tinha perdido a demonstração visual. Corrigido
publicando cada registro na exchange de eventos, com chave `chamada.<metodo>` —
o requisito C servindo ao requisito A.

**10. Faltavam `__init__.py`** em `minigrid/trabalhador` e `minigrid/painel`.
Funcionava localmente por pacote de espaço de nomes; quebraria no empacotamento
da imagem.

**11. O cliente lia um `.jar` como texto UTF-8.** Submeter tarefa JVM falharia
com `UnicodeDecodeError`, e a mensagem não diria o motivo. Agora o runtime
decide: fonte é lida como texto, bytecode como bytes e codificado em base64.

**12. O roteiro do vídeo mandava submeter um `.jar` que não existia.** Criado
`scripts/gerar-tarefa-jvm.sh`, que empacota só a classe da tarefa — carga, não
infraestrutura.

**13. A matriz de plataforma do CI era teatro.** Ela rodava a mesma suíte duas
vezes no MESMO runner x86, passando `linux/amd64` e `linux/arm64` como variável
de ambiente que nada lia. O painel do GitHub exibia dois check verdes provando
a mesma coisa. Agora são runners de verdade — `ubuntu-latest` e
`ubuntu-24.04-arm` — e um passo final falha se `uname -m` não bater com a
arquitetura esperada. O requisito D passou a ser verificado a cada commit.

### Lacunas encontradas ao validar o pipeline e varrer dados sensíveis

**14. A suíte não tinha como rodar fora desta máquina.** Nenhuma linha do
`pyproject.toml` declarava o cliente HTTP que o `TestClient` do painel usa.
Aqui passava porque este computador tinha um `httpx` vindo de carona de outra
instalação; num runner limpo, `tests/test_painel.py` não chegava a ser
*coletado* e a suíte abortava com `exit 2` — nas duas arquiteturas. É o defeito
mais instrutivo do lote: ele não aparece em nenhuma execução local, só na
primeira instalação limpa, e atingiria qualquer integrante do grupo antes de
atingir o CI. Declarado `httpx2`, que é o que o `starlette` 1.x exige; de
quebra, desapareceu o único aviso que a suíte ainda emitia.

**15. O ID da conta AWS estava em oito lugares versionados**, num repositório
público. Ele não é credencial — ninguém autentica com ele, e a role do OIDC só
pode ser assumida a partir deste repositório —, mas serve de ponto de partida
para enumerar nomes de role e para phishing de suporte. A proteção que ele dava
(recusar rodar na conta errada, engano que só se descobre pela fatura) foi
preservada sem o número: `scripts/lib/comum.sh` fixa a conta no primeiro uso em
`.conta-aws`, fora do git, e recusa qualquer outra depois disso.

**16. O README mandava escrever o IP de casa num arquivo versionado.** Cada
entrada de `ips_permitidos` é dado pessoal, e o Security Group abre Consul e
RabbitMQ — que neste projeto não têm autenticação — justamente para esses
endereços: publicar a lista diria a um estranho exatamente quais IPs alcançam
um Consul sem senha. Agora vai em `local.auto.tfvars`, que o Terraform carrega
sozinho e o `.gitignore` cobre.

**17. O `terraform plan` ia parar no momento exato em que a conta fosse
configurada.** `email_alerta` é obrigatória e não tinha valor versionado, então
o workflow morreria com *No value for required variable* — e só ali, depois dos
segredos existirem, longe de qualquer verificação anterior. O `terraform
validate` do CI não pega isso porque `validate` não resolve valores de
variável. Pior: o mesmo workflow comenta o plano **inteiro** no pull request, e
o endereço apareceria dentro de `subscriber_email_addresses`; o mascaramento de
segredo do GitHub não cobriria, porque ele filtra o log do job e o comentário é
escrito pela API a partir de um arquivo em disco. A variável virou `sensitive`
nas duas declarações, e o valor passa por segredo no CI.

**18. Os workflows da AWS falhavam vermelho antes do bootstrap.** `Imagens`
dispara a cada push e `Desligar` roda por *cron* diário: sem os segredos, o
repositório ficaria permanentemente quebrado e o grupo receberia e-mail de
falha todo dia por uma configuração pendente. Um alarme que sempre soa é um
alarme que ninguém mais lê — e o freio de mão de custo é o último lugar onde se
pode perder isso. Agora há uma porteira (`conta-configurada.yml`) que pula os
jobs com um aviso explicando o que fazer, e eles voltam a rodar sozinhos quando
o segredo existir.

### Lacunas encontradas na auditoria por agentes

Seis auditorias independentes correram o sistema em paralelo, cada uma com uma
lente: requisitos A–G, mensageria e concorrência, coordenação no Consul,
checkpoint e migração, infraestrutura e entrega, e honestidade da suíte de
testes. O que elas acharam mudou a avaliação do projeto num ponto central: **o
sistema não subia corretamente na AWS**. Os seis elos:

**19. `CONSUL` era literal no `docker-compose.yml`.** Todos os vizinhos no mesmo
bloco liam do ambiente; só ele não. A linha `CONSUL=<ip-do-núcleo>:8500` que o
`user-data` da EC2-B escreve era código morto, e o trabalhador ARM registrava
no Consul **errado**. Como checkpoint vive no KV do Consul, uma tarefa migrada
entre os dois hosts **retomava do zero** — a demonstração mais forte do projeto
quebrada, sem nada no log.

**20. O trabalhador ARM arrastava a infraestrutura inteira.** Ele herdava o
`depends_on` da âncora do Compose, então a EC2-B subia Consul, RabbitMQ e
armazém locais. É isso que fazia o defeito 19 ser silencioso: o nome `consul`
resolvia para o vizinho errado em vez de dar erro de conexão.

**21. A unit do systemd do worker JVM era escrita depois do build do
contêiner.** O build falha naquela instância (a imagem base não existe ali), o
`set -e` mata o script, e a unit nunca era criada: o `systemctl start
minigrid-worker-jvm` do roteiro responderia *Unit not found*. Um requisito
inteiro indisponível por causa do build de outro serviço.

**22. O ECR nunca era usado.** `IMAGEM_BASE` tinha uma única ocorrência em todo
o repositório — no próprio Compose. As tags eram `:local`, que não existem no
registro: o `pull` falhava sempre (mascarado por `|| true`) e as instâncias
recompilavam `grpcio` a cada boot, que é exatamente o que o módulo do ECR
existe para evitar.

**23. O freio de emergência falhava.** `destruir.yml` não passava
`email_alerta` nem `ips_permitidos`, e `terraform destroy` **avalia** variáveis
antes de apagar qualquer coisa: a única ação que zera o custo de disco parava
com erro de variável, na hora exata em que alguém quer parar de gastar.

**24. O `list()` sobreviveu no interceptador de CLIENTE.** O defeito 5 foi
corrigido no interceptador de servidor e deixado intacto sessenta linhas abaixo,
no de cliente — que é justamente o que a fachada instala. `acompanhar` não
entregava evento nenhum até a tarefa **terminar**, anulando as cenas de
progresso ao vivo e de migração.

**25. O resultado de toda tarefa JVM era inalcançável.** O trabalhador Python
grava no armazém S3 e publica uma URI `s3://`; o trabalhador JVM gravava no KV
e publicava o **JSON inteiro** no mesmo campo. O materializador o guardava como
`uri_resultado`, e `ObterResultado` o passava ao cliente S3, que levantava
`UriInvalida` — exceção fora do `except` do servicer. Buscar o resultado de uma
tarefa JVM morria com `UNKNOWN`, e a chave onde o resultado realmente estava
não era lida por ninguém. O worker passou a publicar uma URI `consul://`, e o
coordenador a resolver os dois esquemas.

**26. `ObterResultado` devolvia sucesso vazio para tarefa em andamento**, o que
é indistinguível de "o resultado é vazio": o cliente gravava um arquivo de zero
byte e anunciava "0 bytes gravados". O teste que deveria cobrir isso tinha
`not_found` no nome e assertava o **oposto** na asserção.

**27. `Acompanhar` pendurava para sempre num identificador inexistente.** Um
dígito errado e o comando ficava parado, sem saída e sem erro, até `Ctrl-C` —
enquanto `ConsultarEstado` abortava `NOT_FOUND` no mesmo caso.

**28. O painel balanceava eventos entre as abas em vez de difundi-los.** Havia
uma `asyncio.Queue` única para todos os assinantes SSE, e `get()` entrega cada
item a **um** consumidor. Com duas abas abertas, cada uma via metade da
sequência — no módulo cuja tese declarada é ser a prova de que
publicação/assinatura serve a mais de um assinante.

**29. `pika>=1.3`, mas o adaptador `pika.Connection` só existe na 1.5.**
Instalação limpa que resolvesse a versão antiga morreria na subida. Mesma
classe do defeito 14.

**30. O healthcheck do armazém passava com a porta fechada.** O `wget` escrevia
"connection refused" no *stderr*, o `2>&1` capturava, e `grep -q .` achava
conteúdo: o healthcheck dizia "saudável" justamente no caso que existe para
detectar, e os `depends_on: service_healthy` não garantiam nada. O primeiro
conserto também não servia — medido dentro da imagem, o BusyBox `wget` devolve
1 tanto para 401 quanto para conexão recusada, sem corpo em nenhum dos dois. Só
`nc -z` distingue.

**31. A neutralidade de inteiros não era simétrica.** `validar_neutro` aceitava
qualquer `int`, porque em Python qualquer `int` é representável; o lado Java
aceita até `long`. Um valor acima de 2⁶³ gravava checkpoint "neutro" com
sucesso e **matava a tarefa** ao ser retomada num nó JVM, com a mensagem
culpando o checkpoint em vez de quem o escreveu.

**32. Dois defeitos introduzidos pelas próprias correções anteriores.** A
guarda de CI criada para impedir pulos silenciosos procurava o **nome** do
teste, e `-rs` imprime `arquivo:linha: motivo` — ela não podia disparar em
nenhuma circunstância. E a correção do defeito 4 passou a gravar `recebida`
**depois** de publicar, abrindo uma janela em que um trabalhador rápido conclui,
o materializador grava `concluida`, e a escrita atrasada põe `recebida` por
cima — para sempre, porque nenhum evento vem depois.

Dos trinta e dois, vinte e cinco têm teste nomeado para a regressão não voltar.
Os de configuração e documentação são verificados pela execução do pipeline e,
no caso da cadeia de implantação, pelo **script renderizado** pelo Terraform —
não pelo template, que é onde o erro se esconde.

### As quatro lacunas de teste, fechadas

A auditoria encontrou quatro pontos em que a suíte **comprava mais confiança do
que entregava** — todos no requisito E, que é onde o relatório mais se apoia.
Cada um foi fechado com um critério que a suíte antiga não tinha: **sabotei a
produção e verifiquei que o teste novo falha**, com a mensagem certa.

**O checkpoint cruzado passou a executar o MiniGrid.** Os dois testes rodavam
programas Python escritos dentro do próprio arquivo de teste, em dois
contêineres: provavam que `json.dumps` do CPython preserva tipos entre
arquiteturas — verdadeiro, e nada a ver com o requisito. Apagar
`middleware/checkpoints.py` inteiro os deixava verdes. Agora o repositório é
montado em `/app` e os contêineres executam `monte_carlo_pi.executar`,
`validar_neutro` e `Checkpoint` de verdade; o teste afirma que o resultado da
retomada na outra arquitetura é **idêntico** ao de uma execução contínua.
Medido: escreveu em `x86_64`, retomou em `aarch64`, pi igual.

E o `skip` deixou de esconder defeito. Antes, QUALQUER falha do `docker run`
virava pulo — o teste central do requisito E podia desaparecer em silêncio, e
era o único pulo do projeto sem guarda no CI. Agora só pula em indisponibilidade
real de plataforma; falha do código **dentro** do contêiner é erro, com a
mensagem dizendo isso. Foi essa distinção que expôs, na primeira execução, um
erro meu na assinatura de `Checkpoint`.

**A simetria Python↔Java passou a ser verificada por comportamento.** Era um
`grep` que procurava as palavras `Double` e `Float` no fonte Java — palavras que
estão no *Javadoc* da classe. Agora há uma tabela única,
`tests/casos_neutralidade.json`, lida por dois executores que não se conhecem:
`test_tipos.py` roda `validar_neutro` e `CheckpointsSimetriaTest.java` roda
`Checkpoints.validarNeutro`. Os valores são todos representáveis em JSON de
propósito — o checkpoint *atravessa* como JSON, e é o julgamento do que de fato
viaja que precisa ser simétrico. Medido: com a validação Java sabotada para
ACEITAR ponto flutuante, o teste antigo continuava verde e o novo falhou em três
casos, dizendo "a JVM aceitou um valor que a tabela diz NÃO ser neutro".

**O conserto do `PedidoDeMigracao` passou a ser protegido.** Os testes de
integração injetam um dublê que **reimplementa** a linha consertada, inclusive o
`raise`, então o caminho real nunca era exercitado. Há agora dois testes que
passam pelo `executar_tarefa` de verdade, na thread principal. Medido: removendo
o `except PedidoDeMigracao: raise` do executor, o teste falha com
`TarefaFalhou` — que é exatamente o defeito original, em que o gatilho de
sobrecarga marcava a tarefa como falhada em vez de migrada.

**O detector de sobrecarga passou a ser testado fora do modo de encenação.** Os
dois testes do terceiro gatilho usavam `forcar(True)`, e o único teste do
detector assertava `_cpus >= 0.1` e `carga_por_cpu() >= 0.0`, que passariam com
qualquer implementação. Medido: trocar `sobrecarregado()` por `return
self._forcado` — apagando a detecção real inteira — deixava a suíte verde.
Agora há um teste com limiar abaixo da carga e outro com limiar inalcançável:
qualquer implementação que devolva constante falha em um dos dois.

**E a tabela de conformidade deixou de citar provas que não provavam.** Quatro
linhas apontavam para o lugar errado: "ao menos um nó em arquitetura diferente"
citava um teste que só prova que o QEMU está ativo na máquina de quem roda; "o
coordenador com duas réplicas" citava um teste do painel que registra dois
serviços fictícios à mão; "os cinco estados divulgados" citava um teste que
publica **um**; e "absorve o trabalhador quando ele aparece" apontava para o
teste da primeira metade do requisito — a segunda metade não tinha prova
nenhuma. Escrevi o teste que faltava (publica com ninguém consumindo, confirma
que a tarefa espera, e só então liga o trabalhador) e corrigi as citações.

**33. A EC2 recusa acento na descrição de grupo de segurança.** Quatro campos
`description` do módulo de rede estavam escritos em português com acento, como
todo o resto do projeto. `terraform fmt`, `validate` e `plan` passaram nos três
— a validação do Terraform não conhece essa regra. Só o `apply` falhou, já
depois de criar a VPC, com `Character sets beyond ASCII are not supported`. É um
limite da API da EC2, não do Terraform, e por isso nenhuma verificação local
poderia tê-lo pego. As quatro descrições foram desacentuadas; o resto do projeto
segue em português.

**34. A role do OIDC confiava num formato de `sub` que o GitHub não envia.** A
política de confiança casava `repo:LeonardoMarcelo/minigrid:*`, que é o formato
documentado. O valor real que chegou era
`repo:LeonardoMarcelo@<id>/minigrid@<id>:ref:refs/heads/main` — com os
identificadores numéricos interpolados, uma variante que o repositório passou a
emitir. Conferi a política de confiança três vezes concluindo "está correta",
porque conferia contra a minha *suposição* do valor; quem revelou o `sub`
efetivo foi o `userIdentity` do CloudTrail. No caminho, também interpretei mal o
`simulate-principal-policy`: ele avalia políticas de identidade, não de
confiança, e o `implicitDeny` que ele devolvia não dizia nada sobre o problema.
A política passou a aceitar os dois formatos. A lição que fica é de método: para
uma afirmação sobre o que um sistema externo *envia*, ler a configuração do lado
de cá não é evidência.

**35. O roteiro da demonstração não rodava onde a demonstração acontece.** O
`demo.sh` formatava a saída do Consul com `$RAIZ/.venv/bin/python`. Não existe
ambiente virtual nas instâncias EC2 — as imagens são contêineres —, então a
primeira cena falhava exatamente na máquina em que o vídeo seria gravado. Passou
a usar o `python3` do sistema. O defeito sobreviveu porque o script só havia
sido exercitado na máquina de desenvolvimento, onde o venv existe.

**36. A tarefa da cena de migração terminava antes de dar tempo de migrá-la.** O
roteiro pedia 40 milhões de amostras e o script submetia 20 milhões. Medido nas
instâncias: cerca de 1,6 milhão de amostras por segundo, ou seja, a tarefa
*concluía* em menos de meio minuto — a cena que o enunciado exige simplesmente
não acontecia, e a primeira tentativa de gravação a perdeu por isso. São 600
milhões agora, aproximadamente seis minutos de folga.

**37. A cena da eleição derrubava a réplica errada na metade das vezes.** O
roteiro e o script paravam `minigrid-coordenador-1` por suposição. As duas
réplicas sobem idênticas e qualquer uma pode vencer a disputa pelo lock: quando
a líder era a `coordenador-2`, o comando matava o *standby*, e aí não há eleição
alguma a mostrar — o líder continua líder. Ambos passaram a resolver o líder
pelo serviço de nomes antes de escolher o alvo.

**38. A narração da eleição contradizia o comando que a acompanhava.** O texto
falava de morte abrupta, sessão não renovada e expiração de TTL, enquanto o
comando era `docker stop` — que envia SIGTERM, o caminho *ordenado*, em que o
próprio coordenador libera o lock antes de sair. Quem assistisse veria a troca
em cerca de dois segundos ouvindo uma explicação de vinte. Virou `docker kill`,
e o contraste entre os dois modos passou a ser material da narração, que é onde
ele ensina algo: ordenado ~2 s porque o lock é liberado, abrupto ~20 s porque
ninguém libera nada e só o TTL resolve.

**39. A legenda afirmava um número medido em outra máquina.** O `.srt` dizia
"25,5 segundos", decompostos em 20,1 e 2,2 — uma medição local que não se
reproduz nas instâncias. Como a legenda é gerada a partir de uma tabela de
narração, e não escrita à mão, bastou corrigir a tabela e regerar.

**40. A cena 2 anunciava a prova da fila e não mostrava nada.** Descoberto
ensaiando o roteiro na própria instância: o script imprimia o título "A tarefa
passou pela FILA DURÁVEL" e, embaixo, nada. O `python3 -c` tinha aspas escapadas
dentro de uma f-string — erro de sintaxe — e terminava em `|| true`, que engolia
o erro. O agravante é que o docstring de `mostrar_coordenadores.py`, no mesmo
diretório, já advertia contra exatamente este erro, com estas palavras: "ficou
ilegível a ponto de estar quebrado sem ninguém notar". A lição estava escrita e
foi repetida no mesmo arquivo. A formatação virou `scripts/lib/mostrar_fila.py`,
e o teste que pega a *classe* do defeito está em `tests/test_scripts_demo.py`:
extrai todo `python3 -c '...'` do `demo.sh` e compila. Medido em RED — com o
one-liner antigo ele falha apontando o erro de sintaxe.

**41. Os contadores da interface do RabbitMQ não são instantâneos.** A cena 3
mostrava "mensagens na fila jvm: 0" mesmo havendo mensagem esperando — conferido
pela API de listagem, que acusava `prontas=1` na mesma fila. A API de
gerenciamento atualiza os contadores em intervalos, e a consulta saía logo após
o submit. A cena agora espera o contador refletir, com teto de 16 s.

**42. `esperando` e `em_voo` são provas ruins para a cena 2.** São fotografias
sujeitas a corrida: os dois trabalhadores consomem na hora, então o número
honesto é quase sempre zero, e a cena parecia vazia mesmo funcionando. O que não
depende de corrida é `publicadas`, contador acumulado que só cresce. A cena passa
a mostrar os três, dizendo em voz alta por que o zero ali não é falha.

**43. A afirmação de 20 segundos para a eleição era otimista.** Duas execuções na
AWS deram 20 s e 23 s. O TTL da sessão é 10 s e o Consul aplica até o dobro como
margem, então a faixa real é de 20 a 25 s, e é isso que o roteiro, o script e a
legenda dizem agora. Um número único medido uma vez não é uma medição.

**44. O terceiro gatilho de migração virava laço, e isto é o achado mais sério
da entrega.** Encontrado nos logs do trabalhador na AWS, durante o ensaio do
roteiro: **8532 entregas da mesma mensagem** numa fila com três publicações.

```
devolvendo tarefa 75664e... à fila: carga por CPU acima de 2.0
tarefa 75664e... retomada de 0.74 (escrito por trabalhador-07dce...)
devolvendo tarefa 75664e... à fila: carga por CPU acima de 2.0
tarefa 75664e... retomada de 0.74 (escrito por trabalhador-07dce...)
   ... a cada ~90 ms, indefinidamente
```

O gatilho de sobrecarga devolvia a tarefa à fila; o **mesmo** trabalhador — o
único consumidor apto — pegava de volta em noventa milissegundos; a carga
seguia acima do limiar porque nada havia mudado; e devolvia outra vez. O nó
queimava CPU em ida e volta de checkpoint em vez de executar, o que alimentava
a própria carga alta que disparava o gatilho. A tarefa não estava perdida e o
progresso não regredia, mas convergia a passo de lesma e o nó ficava inútil.

O diagnóstico corrige um raciocínio que estava errado desde o projeto:
devolver trabalho só ajuda se houver **outro** nó para pegá-lo, e o trabalhador
não tem como saber se há. O código já tinha esse instinto para falha de código
— "falha de CÓDIGO não se resolve reentregando: a mensagem é confirmada para a
tarefa não voltar à fila e morrer em laço" — e não o aplicou aqui.

A defesa possível é temporal: pedir migração no máximo uma vez por janela
(`ESPERA_SOBRECARGA`, 60 s por omissão). Se ninguém assumiu naquele intervalo,
executar aqui, mesmo saturado, é melhor que ricochetear. Medido por sabotagem:
removendo a janela, o teste do laço falha no segundo pedido.

**45. A fixture do cliente esperava na barreira errada.** O teste do standby
passou seis de seis vezes isolado e falhou na suíte completa, em
`resolver_lider`, com "nenhum líder". A fixture esperava `eleicao.sou_lider()`
— o que a réplica **acredita**, tendo o lock em mãos — e o código sob teste
pergunta ao **Consul**, por serviço e tag, cuja visão depende de o check de TTL
passar e de a tag propagar no catálogo. São duas verdades com atrasos
diferentes; esperar numa e consultar a outra é uma corrida, e sob a carga da
suíte inteira ela se manifesta. A fixture passou a esperar pela mesma pergunta
que o código faz.

Também ficaram sem correção, com o risco declarado: a ausência de
`check-and-set` nas escritas do KV (duas réplicas materializam, e a última a
escrever vence, podendo regredir o estado exibido); o campo `tentativas`, que a
documentação diz crescer a cada reentrega e que nada incrementa, deixando uma
tarefa com entrada inválida em laço de reentrega; e o estouro de tempo, que
marca `falhou` **e apaga o checkpoint**, de modo que nenhuma tarefa mais longa
que o limite por entrega pode concluir.
