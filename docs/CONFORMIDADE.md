# Matriz de conformidade com o enunciado

Cada exigência, onde ela está, e o que a prova. Linha sem prova é trabalho que
falta — não item a justificar.

## A. Camada de middleware

| Exigência | Arquivo | Prova |
|---|---|---|
| Organização em camadas (aplicação, middleware, transporte, SO/ambiente) | `minigrid/` + `middleware/transporte.py` | diagrama `diagrama/arquitetura.png`; relatório §1 |
| Interface simples e uniforme (submeter, consultar, obter) | `middleware/cliente.py` | `test_cliente.py` (12 testes) |
| Cliente não conhece endereço nem quantidade de trabalhadores | `cliente.py:__init__` | `test_a_fachada_nao_recebe_endereco_de_coordenador_nem_de_trabalhador`; `test_o_cliente_de_linha_de_comando_nao_oferece_escolher_no` |
| Interceptador que captura **todas** as chamadas | `middleware/interceptadores.py` | `test_interceptadores.py` (11 testes); `test_coordenador.py::test_toda_chamada_passa_pelo_interceptador` |
| Interceptador registra tempo de resposta | idem | `test_o_registro_guarda_o_tempo_de_resposta` |
| Interceptador registra origem | idem | `test_o_registro_guarda_a_origem_da_chamada` |
| Wrapper de programa legado de linha de comando | `middleware/wrapper_cli.py` | `test_convert_reduz_uma_imagem_de_verdade` (conversão real) |
| Legado tratado como serviço como qualquer outro | `catalogo/imagem-convert` | `test_catalogo_anuncia_nativos_e_legado_no_mesmo_formato` |

## B. Comunicação cliente ↔ coordenador

| Exigência | Arquivo | Prova |
|---|---|---|
| Chamadas remotas para submissão e consulta | `api/minigrid.proto` | `test_contrato.py` (6 testes) |
| Tecnologia escolhida explicada no relatório | — | relatório §2.1 |
| Como a interface foi definida | IDL em `api/minigrid.proto` | relatório §2.1 |
| Como o framework empacota os parâmetros | Protocol Buffers | relatório §2.1 |
| Ao menos uma operação assíncrona com identificador | `servidor.py:Submeter` | `test_submeter_devolve_id_na_hora_e_enfileira` |
| Notificação quando o resultado está pronto | `servidor.py:Acompanhar` | `test_acompanhar_entrega_em_tempo_real_e_nao_so_no_fim` |

## C. Comunicação orientada a mensagens

| Exigência | Arquivo | Prova |
|---|---|---|
| Middleware orientado a mensagens | RabbitMQ, `middleware/mensageria.py` | `test_mensageria.py` (12 testes) |
| Filas persistentes; nada se perde com trabalhador desligado | filas `durable`, `delivery_mode=2` | `test_tarefa_publicada_sem_nenhum_consumidor_espera_na_fila` |
| Desacoplamento no tempo | idem | `test_trabalhador.py::test_tarefa_com_afinidade_que_ninguem_atende_espera_na_fila` |
| Os cinco estados divulgados em publicação/assinatura | exchange `minigrid.eventos` | `test_contrato.py` (os cinco no enum) + `test_migracao.py` (`migrada`), `test_trabalhador.py` (`concluida`, `falhou`), `test_coordenador.py` (`recebida`, `em_execucao`) |
| Vários clientes e um painel podem acompanhar | fila exclusiva por assinante | `test_painel.py::test_fluxo_sse_emite_o_evento_publicado` |
| Classificação dos fluxos (sincronismo, persistência, granularidade) | — | relatório §3, 15 fluxos |

## D. Virtualização e heterogeneidade

| Exigência | Arquivo | Prova |
|---|---|---|
| Contêineres com receita declarativa | `docker/Dockerfile.base`, `Dockerfile.trabalhador` | `validar.yml` job `imagens` constrói as duas arquiteturas |
| Limites de CPU e memória definidos | `docker-compose.yml` `deploy.resources.limits` | cpus 0.50, memory 512M, pids 128 |
| Isolamento por namespaces e camadas | contêiner | relatório §4.1 |
| Segundo tipo: máquina virtual de processo | `worker-jvm/` | `ExecutorBytecodeTest` (13 testes) |
| Ao menos um nó em arquitetura diferente | `terraform/modules/computacao` (`t4g.small`) | a matriz do CI roda a suíte em `aarch64` NATIVO e falha se `uname -m` não bater (`validar.yml`); o `t4g.small` em si é verificado por `terraform validate` |
| Qual interface cada ambiente imita | — | relatório §4.1 |
| Comparação de custo de inicialização e isolamento | `scripts/medir-ambientes.sh` | relatório §4.2, números medidos |

## E. Migração de código

| Exigência | Arquivo | Prova |
|---|---|---|
| Tarefas enviadas como código + dados (mobilidade fraca) | `trabalhador/executor.py` | `test_executor.py` (15 testes) |
| Trabalhador recebe, instancia e executa | idem | `test_tarefa_simples_devolve_resultado` |
| Migrar tarefa em andamento por desligamento | `consumidor.py:parar` | `test_migracao.py::test_sigterm_devolve_a_tarefa_a_fila_e_publica_migrada` |
| Migrar por sobrecarga | `trabalhador/sobrecarga.py` | `test_sobrecarga_devolve_a_tarefa_sem_perder_progresso` |
| Retomar do último checkpoint | `middleware/checkpoints.py` | `test_tarefa_migrada_retoma_do_checkpoint_e_nao_do_zero` |
| Migração entre ambientes heterogêneos explicada | — | relatório §5.4 |
| Checkpoint atravessa arquiteturas | `tipos.py:validar_neutro` | `test_checkpoint_escrito_em_uma_arquitetura_retoma_na_outra` |
| Quais recursos locais reestabelecer no destino | — | relatório §5.5, tabela de 7 itens |

## F. Nomeação e coordenação

| Exigência | Arquivo | Prova |
|---|---|---|
| Trabalhadores sem endereço fixo | `middleware/descoberta.py` | `test_descoberta.py` (13 testes) |
| Cada um se registra ao iniciar | `RegistroTrabalhador.entrar` | `test_trabalhador_registrado_aparece_entre_os_saudaveis` |
| Coordenador com ao menos duas réplicas | `coordenador-1` e `-2` no compose | `test_cliente.py` (duas réplicas gRPC reais com eleição real) e `test_eleicao.py::test_um_dos_dois_assume_e_o_outro_nao` |
| Eleição automática em caso de falha | `coordenador/eleicao.py` | `test_eleicao.py::test_standby_assume_quando_o_lider_cai` (failover medido) |
| Estrutura de nomes e chaves explicada | — | relatório §6.1 |
| Tempo de expiração das sessões | TTL 10s, LockDelay 2s | relatório §6.3 e §6.4 |
| Como a eleição foi configurada | — | relatório §6.3 |

## G. Empacotamento e execução coordenada

| Exigência | Arquivo | Prova |
|---|---|---|
| Um **único** `docker-compose.yml` | `docker-compose.yml` | `validar.yml` job `compose` falha se houver dois |
| Sobe de forma coordenada com `docker compose up` | `depends_on` com `service_healthy` | `docker compose up -d --wait` |
| Ambiente não-contêiner iniciado por script documentado | `scripts/iniciar-worker-jvm.sh` | documentado no README §5 |
| Sistema funciona antes de o trabalhador se registrar | consumo de fila, sem lista de nós | `test_jvm_integracao.py::test_o_sistema_funcionava_antes_do_worker_jvm_existir` |
| Absorve o trabalhador quando ele aparece | consumo de fila, sem lista de nós | `test_trabalhador.py::test_trabalhador_que_sobe_depois_consome_o_que_estava_esperando` — **ver ressalva no relatório §9**: o caminho ponta a ponta do worker JVM pela fila não tem teste automatizado |

## Artefatos de entrega

| Artefato | Onde | Situação |
|---|---|---|
| Diagrama de arquitetura | `diagrama/arquitetura.mmd` + `.png` | camadas, caminho da tarefa, serviço de nomes, réplicas, virtualização por nó |
| Diagrama de fluxo (extra) | `diagrama/fluxo-tarefa.mmd` + `.png` | sequência completa, incluindo migração |
| Relatório técnico | `RELATORIO.md` | 9 seções; as 7 exigidas mais limitações e defeitos |
| Código-fonte | `minigrid/`, `worker-jvm/` | 225 testes Python + 54 Java, com uma tabela de casos compartilhada entre os dois |
| Receita de infraestrutura | `docker/`, `docker-compose.yml`, `terraform/` | `terraform validate` passa |
| README com instruções | `README.md` | AWS como caminho principal, onboarding do grupo, aviso de custo |
| Roteiro do vídeo | `docs/VIDEO.md` | as 5 cenas exigidas, com falas |
| Vídeo | a gravar | seguir `docs/VIDEO.md` com `scripts/demo.sh` |

## Fora de escopo, declarado

| Item | Motivo | Onde está explicado |
|---|---|---|
| Migração de contêiner/VM inteira (bônus) | CRIU não migra entre arquiteturas diferentes, que é a dimensão demonstrada | relatório §8 |
| Alta disponibilidade do Consul | o requisito pede réplicas do coordenador, não do serviço de nomes | relatório §8 |
| TLS, autenticação, autorização | rede fechada por Security Group | relatório §8 |
