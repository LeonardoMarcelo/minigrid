# Roteiro do vídeo de demonstração

As cinco cenas que o enunciado exige, com o comando a digitar, o que a tela
precisa mostrar e a frase a narrar. `./scripts/demo.sh` conduz as cenas 2 a 5
com pausas, para a gravação sair sem digitação ao vivo.

**Duração:** a narração completa, medida pelo gerador de legendas, dá **8,8
minutos de fala**. Com o tempo de execução dos comandos, o vídeo fica entre 10
e 12 minutos. Para encurtar para 8, corte os blocos marcados *"se houver
tempo"* e a tabela de medição da cena 3 — nenhum deles é exigido pelo
enunciado.

Todos os comandos deste roteiro rodam **dentro da EC2-A**, em `/opt/minigrid`,
alcançada por `aws ssm start-session --target <id>`. Não há porta 22 aberta
neste projeto, e isso é parte do que se mostra.

## Antes de gravar

```bash
./scripts/preflight.sh          # ambiente em ordem
./scripts/ligar.sh              # instâncias de pé, imprime os comandos de túnel
./scripts/gerar-tarefa-jvm.sh   # produz minigrid/tarefas_exemplo/MonteCarloPi.jar
./scripts/demo.sh --sem-pausa   # ensaio: confirma que tudo passa
```

> O `gerar-tarefa-jvm.sh` é obrigatório antes da cena 3: o `.jar` da tarefa não
> é versionado, e sem ele a submissão JVM falha com arquivo inexistente. Ele é
> separado do `.jar` do *worker* de propósito — um é a tarefa que viaja na
> mensagem, o outro é a infraestrutura que a executa.

### Os três túneis, antes de qualquer coisa

**As interfaces não têm URL pública.** O security group não abre porta nenhuma
para a internet: o Consul não tem autenticação e a interface do RabbitMQ usa
credencial de desenvolvimento, então deixá-los alcançáveis daria, a um endereço
comprometido, leitura e escrita no estado das tarefas.

O acesso é por túnel do SSM, que autentica pelo IAM. Abra **três terminais** e
deixe um comando rodando em cada um — eles não devolvem o prompt:

```bash
ID=<id-da-ec2-a>    # ./scripts/ligar.sh imprime

# terminal A — painel
aws ssm start-session --target $ID --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8080"],"localPortNumber":["8080"]}'

# terminal B — Consul
aws ssm start-session --target $ID --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8500"],"localPortNumber":["8500"]}'

# terminal C — RabbitMQ
aws ssm start-session --target $ID --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["15672"],"localPortNumber":["15672"]}'
```

**Janelas a deixar abertas** para gravar, lado a lado:

| Janela | Conteúdo |
|---|---|
| 1 | terminal com o cliente, dentro da EC2-A (`aws ssm start-session --target $ID`, depois `sudo -i && cd /opt/minigrid`) |
| 2 | navegador no **painel** `http://localhost:8080` |
| 3 | navegador no **Consul** `http://localhost:8500/ui/dc1/services` |
| 4 | navegador no **RabbitMQ** `http://localhost:15672/#/queues` |

> Se uma aba não carregar, o túnel daquela porta caiu — o SSM encerra sessão
> ociosa. Rode o comando do terminal correspondente de novo.

> **Efeito colateral bom para a gravação:** como tudo aparece como
> `localhost`, nenhum IP público entra em cena. Um problema menos na lista de
> dados sensíveis no fim deste roteiro.

---

## Cena 1 — inicialização e registro no serviço de nomes

A cena exige **três** coisas na tela, nesta ordem: a infraestrutura nascendo
pelo Terraform, os componentes subindo por um comando só, e os nós aparecendo
sozinhos no serviço de nomes.

**Primeiro, a infraestrutura.** Grave o `apply` que acende as instâncias — é o
único momento do vídeo em que a nuvem é criada:

```bash
cd terraform/environments/demo
terraform apply -var="criar_instancias=true"
terraform output
```

> *"A infraestrutura inteira é código: duas instâncias, uma x86 e uma ARM, a
> rede, o registro de imagens e o orçamento com alertas. Note que o apply
> anterior, o gratuito, já tinha armado as guardas de custo — o alarme existe
> antes de haver o que gastar."*

**Mostrar:** o `terraform output`, que imprime os **comandos de túnel** para
o painel, o Consul e o RabbitMQ — e o custo por hora.

> Vale uma frase sobre isso, porque é decisão de desenho e não detalhe de
> operação: *"note que não há URL pública nenhuma. O security group não abre
> porta para a internet, porque o Consul deste projeto não tem autenticação —
> quem chegasse à porta 8500 teria escrita no estado das tarefas. O acesso é por
> túnel, autenticado pelo IAM."*

**Segundo, os componentes.** Entre na EC2-A e suba a composição:

```bash
aws ssm start-session --target <id-da-ec2-a>
cd /opt/minigrid
docker compose up -d --wait
docker compose ps
```

> *"Um arquivo `docker-compose.yml`, um `docker compose up`. Esta é a exigência
> do requisito G. O `user-data` já havia feito isso no boot, então aqui ele é
> idempotente — e é de propósito: a instância é útil desde o primeiro apply,
> sem esperar pipeline nenhum."*

> *"Repare que nenhum trabalhador tem endereço configurado. Eles se registram
> sozinhos no serviço de nomes — e na verdade vão além: não escutam porta
> alguma, são consumidores de fila. Não há endereço para o cliente conhecer."*

```bash
docker compose run --rm cliente trabalhadores
```

**Mostrar na tela:** a aba do Consul, serviço `trabalhador`, e os nós
aparecendo com a arquitetura em `Meta`.

> *"E aqui estão as duas réplicas do coordenador. Só uma carrega a tag `lider`
> — ela ganhou um lock de sessão no Consul."*

**Mostrar:** Consul → Services → `coordenador`, as duas instâncias, uma com a
tag `lider`.

---

## Cena 2 — submissão por RPC e passagem pela fila

> *"Submeter é uma chamada remota em gRPC, e ela é assíncrona: devolve o
> identificador na hora, sem esperar a tarefa executar."*

```bash
ID=$(docker compose run --rm -T cliente submeter /tarefas/monte_carlo_pi.py \
     --entrada '{"amostras": 4000000, "semente": 7}')
echo $ID
```

> *"O identificador voltou em milissegundos, para uma tarefa que vai levar
> minutos. O coordenador publicou na fila e respondeu."*

**Mostrar:** aba do RabbitMQ, fila `minigrid.tarefas.python.qualquer`, com a
mensagem passando por ela.

> *"A fila é durável e as mensagens persistentes. Se nenhum trabalhador
> estivesse de pé, a tarefa esperaria aqui — é o desacoplamento no tempo que o
> requisito C pede."*

```bash
docker compose run --rm cliente acompanhar $ID
```

> *"`Acompanhar` é um fluxo: o servidor empurra cada mudança de estado. O
> cliente não consulta em laço."*

**Mostrar:** o painel, a linha da tarefa indo de `recebida` a `em_execucao`
com a barra de progresso avançando.

> Vale uma frase sobre o cliente, se houver tempo: *"e note que eu nunca passei
> endereço de coordenador nenhum para este comando — só o serviço de nomes. É a
> transparência de localização, e há um teste que verifica literalmente a
> assinatura da fachada para garantir que ela não aceite um endereço."*

---

## Cena 3 — dois tipos de ambiente virtualizado

> *"O requisito D pede pelo menos dois tipos de virtualização, e ao menos um nó
> em arquitetura de processador diferente. Vamos aos três ambientes."*

**Primeiro: contêiner x86_64, na EC2-A.**

```bash
docker compose run --rm cliente submeter /tarefas/contar_primos.py \
  --entrada '{"inicio": 2, "fim": 500000}'
```

**Mostrar:** painel, coluna `arquitetura` = `x86_64`.

**Segundo: contêiner aarch64, na EC2 Graviton. Sem emulação.**

```bash
docker compose run --rm cliente submeter /tarefas/monte_carlo_pi.py \
  --afinidade arm64 --entrada '{"amostras": 4000000, "semente": 7}'
```

**Mostrar:** painel, coluna `arquitetura` = `aarch64`, em destaque.

> *"Esta tarefa rodou em ARM nativo, num processador Graviton. Não é emulação —
> e, curiosamente, o Graviton é mais barato por hora que o x86 equivalente."*

Para provar na tela, por SSM na EC2-B:

```bash
uname -m           # aarch64
```

**Terceiro: a máquina virtual de processo. Fora de contêiner.**

> *"O segundo tipo de virtualização é a JVM. E repare: ela NÃO está no
> `docker-compose.yml`. O requisito G manda que o ambiente que não é contêiner
> seja iniciado por um script — e o sistema tem de funcionar antes dele
> existir."*

```bash
docker compose run --rm cliente submeter /tarefas/MonteCarloPi.jar --runtime jvm
```

> O ponto de entrada não precisa ser informado: com `--runtime jvm` o cliente
> usa `br.minigrid.tarefas.MonteCarloPi`. E o `.jar` é lido como **bytes e
> codificado em base64**, não como texto — um detalhe que custou um defeito
> para aparecer.

**Mostrar:** RabbitMQ, fila `minigrid.tarefas.jvm.qualquer` com **1 mensagem
esperando**. A tarefa foi aceita e está na fila; ninguém a executa ainda.

> *"A tarefa está aceita, na fila, esperando. Isto é o oposto de ser recusada:
> uma grade que rejeitasse trabalho por falta de nó adequado não teria
> desacoplamento no tempo nenhum. Agora ligo o trabalhador JVM."*

```bash
sudo systemctl start minigrid-worker-jvm      # na EC2-B
```

> A unidade já vem instalada e habilitada pelo `user-data`, mas **não
> iniciada** — justamente para esta cena existir. Fora da AWS, o equivalente é
> `./scripts/iniciar-worker-jvm.sh`.
>
> **Confira antes de gravar:** habilitada significa que ela sobe sozinha se a
> instância reiniciar. Se você religou a EC2-B entre o ensaio e a gravação, o
> worker já está no ar e a cena perde o sentido. Rode na EC2-B:
>
> ```bash
> sudo systemctl status minigrid-worker-jvm   # tem de estar inactive
> sudo systemctl stop   minigrid-worker-jvm   # se estiver rodando
> ```

**Mostrar:** Consul, o nó `trabalhador-jvm-...` aparecendo com
`ambiente=jvm`; e o painel, a tarefa saindo de `recebida` para `concluida`.

> *"O sistema o absorveu sozinho. Ninguém reconfigurou nada, ninguém reiniciou
> nada. E não é um caso especial no código: trabalhadores são consumidores de
> fila, e o sistema nunca consulta uma lista de nós para decidir se aceita uma
> tarefa."*

Se sobrar tempo, a tabela de comparação dos três ambientes, com números medidos
nesta infraestrutura:

```bash
./scripts/medir-ambientes.sh
```

| Ambiente | O que a máquina virtual imita | Tempo medido |
|---|---|---|
| Contêiner `aarch64` nativo | chamadas de sistema do Linux | **0,253 s** |
| Contêiner `x86_64` sob QEMU | as mesmas chamadas, outra ISA | **0,341 s** |
| JVM | um conjunto de instruções abstrato | **0,032 s** |

> *"A JVM é a mais rápida aqui porque o JIT compila o laço aritmético para
> código nativo. O contêiner emulado é o mais lento, e a diferença é o preço da
> tradução de instruções — não da virtualização em si."*

---

## Cena 4 — migração de tarefa em andamento

> *"Agora o requisito E. Vou submeter uma tarefa longa e desligar o trabalhador
> no meio dela."*

```bash
ID=$(docker compose run --rm -T cliente submeter /tarefas/monte_carlo_pi.py \
     --entrada '{"amostras": 600000000, "semente": 7}')
docker compose run --rm cliente acompanhar $ID &
```

**Esperar o primeiro checkpoint aparecer** (o `demo.sh` espera por você e
imprime o valor). Mostrar o checkpoint gravado:

```bash
curl -s "http://localhost:8500/v1/kv/minigrid/checkpoints/$ID?raw=true" | jq
```

> *"Este é o checkpoint. Note que não há um único número de ponto flutuante
> aqui: o progresso é string decimal, e os contadores são inteiros. É essa
> disciplina que permite retomar em outra arquitetura — e ela não é só
> convenção: há validação que recusa `float` e `tuple` na hora de GRAVAR, nos
> dois lados, no Python e no Java."*

```bash
docker stop minigrid-trabalhador
```

**Mostrar:** painel, o estado indo para **`migrada`** (amarelo).

> *"O trabalhador recebeu SIGTERM. Antes de sair, ele cancelou o consumo,
> publicou `migrada` e devolveu a tarefa à fila com o checkpoint. A ordem
> importa: cancelar o consumo primeiro é o que impede o broker de devolver a
> tarefa ao nó que está morrendo."*

```bash
docker start minigrid-trabalhador
```

**Mostrar:** o painel, o progresso **retomando de onde parou** — não de zero — e
a coluna `trabalhador` mudando de nome.

> *"Outro nó pegou a tarefa e retomou do progresso que está na tela — não de
> zero. O identificador não mudou. Para o cliente, é a mesma tarefa: ele viu um evento `migrada` e o
> progresso continuar."*

```bash
docker compose run --rm cliente resultado $ID
```

> *"E o resultado é idêntico ao de uma execução sem interrupção. Migrar não
> trocou correção por disponibilidade."*

> **Este é um dos três gatilhos.** Se houver tempo, vale dizer os outros dois em
> uma frase: *"além do desligamento ordenado, a migração também dispara por
> morte abrupta do nó — aí quem devolve a tarefa é o broker, e um vigia no
> coordenador publica o evento — e por sobrecarga, quando o detector lê o
> `cpu.max` do cgroup e o trabalhador pede para ser substituído."*

### O caso mais forte: cruzar de ARM para x86 no meio da execução

**Esta é a cena que não dá para deixar de fora.** Migrar entre dois contêineres
da mesma arquitetura prova que o checkpoint funciona; migrar de `aarch64` para
`x86_64` prova que ele é **neutro de arquitetura** — e é por isso que `float` e
`tuple` são proibidos na gravação do checkpoint.

Precisa de **duas sessões SSM abertas**: uma na EC2-A (x86) e uma na EC2-B
(ARM). O truque é forçar quem pega a tarefa primeiro.

Na EC2-A, derrube o trabalhador x86 para que só o ARM esteja disponível:

```bash
docker stop minigrid-trabalhador
```

Submeta com afinidade `qualquer` — não `arm64`. A afinidade tem de permitir as
duas arquiteturas, senão a tarefa nunca poderia cruzar:

```bash
ID=$(docker compose run --rm -T cliente submeter /tarefas/monte_carlo_pi.py \
     --entrada '{"amostras": 600000000, "semente": 7}')
docker compose run --rm cliente acompanhar $ID &
```

**Mostrar:** painel, coluna `arquitetura` = **`aarch64`**. Só o nó ARM existia
para pegar.

**Esperar o primeiro checkpoint.** Religue o x86 e mate o ARM:

```bash
docker start minigrid-trabalhador                      # na EC2-A
docker stop minigrid-trabalhador-arm64                 # na EC2-B, outra sessão
```

**Mostrar, lado a lado:** o painel com o estado `migrada` e, logo depois, a
coluna `arquitetura` da MESMA tarefa mudando de `aarch64` para **`x86_64`**,
com o progresso continuando de onde estava.

> *"A mesma tarefa, o mesmo identificador, o mesmo checkpoint — e duas
> arquiteturas de processador diferentes. O estado foi escrito num Graviton ARM
> e lido num Xeon x86. Isso só funciona porque o checkpoint é JSON com inteiros
> e strings: nada de ponto flutuante, cuja representação eu não controlo, e
> nada de tupla, que não sobrevive à ida e volta em JSON. A validação recusa os
> dois na hora de GRAVAR, nos dois runtimes — no Python e no Java."*

```bash
docker compose run --rm cliente resultado $ID
```

> *"E o resultado é o mesmo que uma execução contínua daria."*

---

## Cena 5 — eleição de novo coordenador

> *"Por último, o requisito F. Vou matar a réplica principal do coordenador."*

```bash
# Descobrir quem É o líder — as duas réplicas sobem iguais e qualquer uma
# pode ter vencido a disputa. Parar a outra não demonstra eleição nenhuma.
curl -s http://localhost:8500/v1/kv/minigrid/lider/endereco?raw=true

# `kill`, não `stop`: SIGKILL é a morte abrupta que o enunciado pede.
docker kill minigrid-coordenador-2      # troque pelo líder que apareceu acima
```

**Mostrar:** o painel, seção "Réplicas do coordenador" — a que era líder
desaparece.

> *"O líder morreu sem avisar ninguém. Não teria como: a morte foi abrupta. O
> que acontece é que a sessão dele no Consul deixa de ser renovada, expira, e o
> Consul libera o lock. O standby, que estava parado numa consulta bloqueante,
> acorda e assume."*

```bash
# acompanhar a troca
watch -n1 'curl -s http://localhost:8500/v1/kv/minigrid/lider/endereco?raw=true'
```

> *"Medido nestas instâncias, em duas execuções: vinte e vinte e três
> segundos para a morte abrupta. E o número
> tem história — o documento de design prometia dez, o TTL da sessão, até
> descobrirmos que o Consul aplica até o DOBRO do TTL como margem antes de
> invalidar a sessão."*

**Vale contrastar os dois modos de falha** — é a diferença entre o sistema ser
avisado e ter de adivinhar:

| Como o líder morre | Comando | Medido | Por quê |
|---|---|---|---|
| Ordenada | `docker stop` (SIGTERM) | **~2 s** | o coordenador LIBERA o lock antes de sair |
| Abrupta | `docker kill` (SIGKILL) | **20–25 s** | ninguém libera nada; espera o TTL expirar |

> *"O sistema não tem como distinguir um processo morto de um processo lento.
> O TTL é exatamente essa aposta: vinte segundos de indisponibilidade da
> submissão em troca de nunca ter dois líderes ao mesmo tempo. Se eu encurtar
> o TTL, um coordenador só com uma pausa longa de GC perderia a liderança sem
> ter falhado."*

**Mostrar:** painel, a OUTRA réplica agora marcada **LÍDER**.

> *"E o cliente continua submetendo, sem reconfigurar nada. Ele resolve o líder
> pelo serviço de nomes a cada chamada."*

```bash
docker compose run --rm cliente submeter /tarefas/contar_primos.py \
  --entrada '{"inicio": 2, "fim": 100000}'
```

---

## Fechamento

> *"Resumindo: o cliente submeteu tarefas sem nunca saber onde elas rodavam.
> Elas executaram em contêineres de duas arquiteturas diferentes e numa máquina
> virtual de processo. Uma delas trocou de nó no meio da execução e terminou
> correta. E o coordenador foi substituído sem a aplicação perceber."*

**Mostrar por último:** o painel com a aba "Chamadas interceptadas".

> *"E tudo isso foi medido pelo interceptador do middleware: método, origem e
> tempo de resposta de cada chamada que atravessou o sistema. O painel é outro
> processo e não enxerga a memória do coordenador — então cada registro viaja
> até aqui pela própria exchange de eventos. O requisito do interceptador
> servindo ao requisito da publicação e assinatura."*

```bash
./scripts/desligar.sh      # desligar na frente da câmera
./scripts/custo.sh --credito 50
```

> *"E desligo as instâncias, porque crédito de nuvem não espera."*

---

## Conferir antes de enviar

- [ ] As cinco cenas aparecem, na ordem
- [ ] O `.jar` da tarefa foi gerado **antes** de gravar
- [ ] O `uname -m` do nó ARM está **legível** na tela
- [ ] A fila `jvm` aparece com mensagem **esperando**, antes de o worker subir
- [ ] O estado `migrada` aparece no painel
- [ ] O progresso **não** volta a zero depois da migração
- [ ] O checkpoint na tela **não** tem ponto flutuante
- [ ] A troca de líder aparece no painel
- [ ] O cliente submete com sucesso **depois** da troca
- [ ] As instâncias foram desligadas ao fim

---

## Gravar e legendar

### A legenda

`docs/legendas-video.srt` traz a narração inteira — 107 legendas, no máximo duas
linhas de 42 caracteres cada, que é o que cabe em tela sem cobrir o terminal.

As marcações de tempo são **estimativas** enquanto o vídeo não existe. Depois de
gravar, anote o instante real em que cada cena começa e regere:

```bash
./scripts/gerar-legendas.py --cena 1=32 --cena 2=118 --cena 3=190 \
                            --cena 4=305 --cena 5=420 --cena 6=480
```

O texto da narração vive **dentro** do gerador, não no `.srt`. É o que impede a
divergência clássica entre o roteiro e a legenda: corrigir uma fala num lugar
corrige nos dois. O gerador também recusa produzir legendas sobrepostas — se a
narração de uma cena não couber antes da seguinte, ele adia a próxima e avisa.

Falando mais rápido ou mais devagar que o padrão de 14 caracteres por segundo:

```bash
./scripts/gerar-legendas.py --cps 17     # locução apressada
./scripts/gerar-legendas.py --cps 12     # locução calma
```

### Gravar a tela (macOS)

Nativo, sem instalar nada — `Shift`+`Command`+`5`, "Gravar tela inteira". Ou
por linha de comando, com áudio do microfone:

```bash
ffmpeg -f avfoundation -framerate 30 -i "1:0" -c:v libx264 -preset veryfast \
  -pix_fmt yuv420p -c:a aac minigrid-bruto.mp4
```

Confira antes os índices dos dispositivos na sua máquina — eles mudam:

```bash
ffmpeg -f avfoundation -list_devices true -i ""
```

### Juntar vídeo e legenda

Duas opções, e a escolha importa:

```bash
# 1. Legenda ANEXADA: dá para ligar e desligar no player. Preferível.
ffmpeg -i minigrid-bruto.mp4 -i docs/legendas-video.srt \
  -c copy -c:s mov_text -metadata:s:s:0 language=por minigrid.mp4

# 2. Legenda QUEIMADA na imagem: aparece em qualquer player, inclusive os que
#    ignoram faixa de legenda. Mais seguro para entrega, e irreversível.
ffmpeg -i minigrid-bruto.mp4 \
  -vf "subtitles=docs/legendas-video.srt:force_style='FontSize=18,Outline=2'" \
  -c:a copy minigrid.mp4
```

Para a entrega, a **queimada** é a aposta mais segura: não depende de o
avaliador saber ligar a faixa de legenda.

### Conferir a sincronia antes de entregar

```bash
ffprobe -v error -show_entries format=duration -of csv=p=0 minigrid.mp4
```

Compare com a última marcação do `.srt` (hoje, `00:08:45`). Se o vídeo for mais
curto que a legenda, há fala sem imagem — regere com os `--cena` corretos.

### Nada sensível na tela

Esta é a conferência que não dá para refazer depois de publicar o vídeo:

- [ ] Nenhum `cat .env` e nenhum log com `S3_SECRET_KEY` ou senha do RabbitMQ.
      **É a única credencial de verdade que a gravação pode alcançar** — o
      resto são valores de desenvolvimento ou identificadores
- [ ] O **ID da conta AWS** não aparece. A cena 1 é a de risco: o
      `terraform output` imprime `registro_ecr` e `urls_ecr`, e **o endereço do
      ECR contém o número da conta** (`<conta>.dkr.ecr.us-east-1...`). Se quiser
      mostrar o output, use `terraform output como_inspecionar` em vez do
      `terraform output` sem argumento
- [ ] Se o console da AWS aparecer, o canto superior direito mostra conta e
      usuário — recorte, ou não mostre o console
- [ ] O prompt do seu shell não revela nome de usuário ou máquina que você não
      queira publicar

> **O que deixou de ser problema:** não há mais IP público em cena. As três
> interfaces são acessadas por túnel e aparecem como `localhost`, e a lista
> `ips_permitidos` está vazia porque nenhuma porta é aberta para a internet.
> Antes, o IP da instância aparecia na barra de endereço de três abas e o IP de
> casa de cada integrante estava no `local.auto.tfvars`.
