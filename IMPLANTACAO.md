# Implantação do Painel na Nuvem

Como publicar o painel web fora do computador local. A coleta, a classificação, a triagem e as chaves de API continuam no computador de quem pesquisa; o uso local está no `README.md`.

## Implantação do Painel na Nuvem (Oracle Cloud)

Só o painel vai para o servidor: a coleta, a triagem e as chaves de API continuam na máquina de quem pesquisa. A primeira implantação usa o banco de demonstração, sempre com login. O painel roda atrás do Caddy, que emite e renova o certificado HTTPS do domínio.

**Na Oracle Cloud (uma vez):**

1. Crie uma instância Ubuntu 22.04 ou 24.04 (por exemplo, *VM.Standard.A1.Flex*) com IPv4 público.
2. Libere as portas 80 e 443 na *Security List* da rede (regras de entrada TCP, origem `0.0.0.0/0`) e no firewall da própria VM:

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

3. No registrador do domínio, crie um registro `A` apontando o nome do painel (por exemplo, `revisao`) para o IP público da VM.

**Na VM:**

```bash
curl -fsSL https://get.docker.com -o get-docker.sh && sudo sh get-docker.sh
sudo usermod -aG docker $USER            # saia e entre de novo na sessão
git clone <URL_DO_REPOSITORIO> painel && cd painel
cp .env.example .env                     # preencha só DOMAIN_NAME (as chaves de API ficam vazias no servidor)
docker compose up -d --build
docker compose exec app python main.py usuario-admin --login <login> --nome "<nome>" --demo
```

Se o repositório for privado, clone com uma chave de implantação (*deploy key*, só leitura) do GitHub cadastrada na VM.

O painel fica em `https://<DOMAIN_NAME>`. O banco, as decisões e as contas ficam no volume `dados` do Docker e sobrevivem a reinícios e atualizações (`git pull && docker compose up -d --build`). Para recomeçar a demonstração do zero: `docker compose exec app python main.py painel-demo && docker compose restart app`.

**Cópias de segurança:** `scripts/backup_db.sh` copia os bancos com o painel no ar (API de backup do SQLite) para `./backups` e apaga as cópias com mais de 14 dias. Para rodar todo dia às 3h, acrescente ao `crontab -e` da VM: `0 3 * * * cd ~/painel && bash scripts/backup_db.sh >> backups/backup.log 2>&1`. Guarde também cópias fora da VM.

**Concorrência:** o SQLite roda em modo WAL (quem lê não espera quem grava; um escritor por vez) com um único processo do servidor.

## Implantação do Painel no Google Cloud Run (PostgreSQL no Neon)

O painel vai para a nuvem; a coleta, a classificação e as chaves de API continuam no computador do pesquisador, sobre o SQLite local (o padrão de todos os comandos), até que se implante o Job de coleta descrito abaixo. Na nuvem, as decisões e as contas ficam num PostgreSQL do Neon; o Cloud Run não guarda arquivos. O banco da nuvem começa vazio: nenhum comando copia para lá o banco com dados reais.

**Antes:** um projeto no Google Cloud com faturamento ativo, o `gcloud` instalado e logado (`gcloud auth login`), o Docker local, e um projeto no Neon com PostgreSQL 16 ou 17 (de preferência na região São Paulo, `aws-sa-east-1`). O banco do Neon já vem com a ordenação `C.UTF-8`, a que o painel exige. Do Neon saem duas URLs: a do pool (com `-pooler` no host), usada pelo painel, e a direta (sem `-pooler`), usada só para migrar. As duas são segredos: nunca vão para arquivo versionado nem para o histórico do terminal (os comandos abaixo as leem do teclado com `read -rs`).

1. Variáveis do terminal e serviços do Google Cloud:
   ```bash
   export PROJETO=<id-do-projeto> REGIAO=southamerica-east1
   export NUMERO=$(gcloud projects describe "$PROJETO" --format='value(projectNumber)')
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com --project "$PROJETO"
   gcloud artifacts repositories create painel --repository-format=docker --location="$REGIAO" --project "$PROJETO"
   ```
2. A URL do pool como segredo, lido pelo Cloud Run:
   ```bash
   read -rs URL && printf '%s' "$URL" | gcloud secrets create painel-database-url --data-file=- --project "$PROJETO"; unset URL
   gcloud secrets add-iam-policy-binding painel-database-url --project "$PROJETO" \
     --member="serviceAccount:${NUMERO}-compute@developer.gserviceaccount.com" --role=roles/secretmanager.secretAccessor
   ```
3. Tabelas e views no Neon (do computador local, com a URL direta) e o primeiro administrador (com a URL do pool):
   ```bash
   read -rs DATABASE_URL_DIRECT && export DATABASE_URL_DIRECT && python main.py pg-migrar; unset DATABASE_URL_DIRECT
   read -rs DATABASE_URL && export DATABASE_URL && DB_BACKEND=postgres python main.py usuario-admin --login <login> --nome "<nome>"; unset DATABASE_URL
   ```
4. Imagem e implantação (uma instância, que dorme sem uso):
   ```bash
   gcloud auth configure-docker "$REGIAO-docker.pkg.dev"
   export IMAGEM="$REGIAO-docker.pkg.dev/$PROJETO/painel/painel:$(git rev-parse --short HEAD)"
   docker build -f Dockerfile.cloudrun --build-arg CODIGO_COMMIT=$(git rev-parse --short HEAD) -t "$IMAGEM" . && docker push "$IMAGEM"
   gcloud run deploy painel --image "$IMAGEM" --region "$REGIAO" --project "$PROJETO" --allow-unauthenticated --timeout=900 --memory=1Gi \
     --max-instances=1 --min-instances=0 --update-secrets=DATABASE_URL=painel-database-url:latest \
     --set-env-vars=PAINEL_HOSTS=painel-${NUMERO}.${REGIAO}.run.app
   ```
   O painel fica em `https://painel-<número do projeto>.southamerica-east1.run.app`, sempre com login. `--allow-unauthenticated` só deixa a página abrir na internet; o acesso continua exigindo usuário e senha do painel.

**Atrás do Firebase Hosting (ou de um domínio próprio):** quando o painel é aberto por outro endereço, como `https://<projeto>.web.app` com um `rewrites` do Firebase Hosting para o serviço, o navegador manda esse endereço no cabeçalho `Origin`, mas o Cloud Run recebe o seu próprio endereço no `Host`. Os formulários (o login também) só aceitam um `Origin` igual ao endereço do próprio pedido ou a um dos endereços de `PAINEL_ORIGENS`:

| Variável | Valor | Regras |
| --- | --- | --- |
| `PAINEL_HOSTS` | o nome que o Cloud Run recebe no `Host`: `painel-<número>.southamerica-east1.run.app` | só nomes de domínio, sem esquema nem porta; separados por vírgula |
| `PAINEL_ORIGENS` | os endereços públicos do proxy: `https://<projeto>.web.app,https://<projeto>.firebaseapp.com` (e, no futuro, `https://<domínio próprio>`) | só `https://<domínio>`, sem porta, caminho, barra final ou `*`; comparação exata; vazia = só o endereço do próprio pedido; lida só com `--servidor` (no computador local não vale) |

O painel nunca lê `X-Forwarded-Host` nem `X-Fh-Requested-Host` para decidir a origem: o endereço do Cloud Run também é público, e esses cabeçalhos podem ser forjados por quem o chama direto. O Firebase Hosting descarta todos os cookies, exceto um chamado `__session`; por isso o painel guarda o token de segurança dos formulários e o da sessão nesse cookie único (`HttpOnly`, `Secure`, `SameSite=Strict`), e toda resposta que grava o cookie sai com `Cache-Control: no-store`, para o CDN nunca guardá-la. A preferência de tema claro ou escuro (cookie `tema`) não passa pelo Firebase: por ali, o painel segue o tema do sistema. Para incluir as origens num serviço que já existe: `gcloud run services update <serviço> --region "$REGIAO" --project "$PROJETO" --update-env-vars='^@^PAINEL_ORIGENS=https://<projeto>.web.app,https://<projeto>.firebaseapp.com'` (o `^@^` troca o separador do `gcloud`, porque o valor tem vírgula).

**Enviar a coleta do computador para a nuvem:** quem tem a permissão de enviar coletas gera o token na página Minha conta do painel e o põe no `.env` local, com o endereço do painel (`PAINEL_NUVEM_URL=https://painel-<número>.southamerica-east1.run.app` e `PAINEL_TOKEN=<token>`). Depois, `python main.py enviar --run <run_id>` (repita `--run` para várias) manda só os dados da coleta daquela execução, sem os arquivos brutos e sem decisões humanas; reenviar a mesma execução só acrescenta e atualiza o que mudou. Uma execução que usa páginas baixadas noutra (`--de`) precisa que aquela seja enviada antes; a mensagem diz qual. O pacote tem uma versão (hoje a 2, que leva também a busca de literatura): ao atualizar o programa, atualize primeiro a nuvem e depois o computador local; enquanto as versões forem diferentes, a nuvem recusa o envio e diz as duas versões.

**Coleta na nuvem (Job do Cloud Run):** a mesma imagem roda os comandos de coleta (`academico`, `buscar-literatura`, `triar-escopo`, `matriz-buscar-documentos`, `matriz-preencher`) como um Job, gravando no PostgreSQL do Neon e guardando os arquivos brutos num bucket do Cloud Storage (uma pasta por banco, `real/` e `vies/`). Duas coletas no mesmo banco nunca rodam juntas: a segunda para com a mensagem "Outra coleta está em andamento neste banco". O Job usa a URL direta do Neon (sem `-pooler`), porque essa trava vale para a conexão inteira. Cada execução do Job é uma chamada paga às APIs: só rode com a autorização de quem pesquisa.

1. Uma conta de serviço própria para a coleta (`coleta@<id-do-projeto>.iam.gserviceaccount.com`), criada no console (IAM e administrador → Contas de serviço), e o bucket, que a coleta escreve e o painel lê:
   ```bash
   export BUCKET=<nome-do-bucket> CONTA_COLETA=coleta@${PROJETO}.iam.gserviceaccount.com
   gcloud storage buckets create gs://$BUCKET --location="$REGIAO" --uniform-bucket-level-access --project "$PROJETO"
   gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:$CONTA_COLETA" --role=roles/storage.objectCreator
   gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:$CONTA_COLETA" --role=roles/storage.objectViewer
   gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:${NUMERO}-compute@developer.gserviceaccount.com" --role=roles/storage.objectViewer
   ```
   A coleta só cria arquivos novos: nunca apaga nem substitui um arquivo bruto.
2. A URL direta e as chaves como segredos, um por vez, lidos do teclado (repita a linha para `SERPAPI_KEY`, `GEMINI_API_KEY` e as outras chaves que os comandos usam, trocando o nome do segredo):
   ```bash
   read -rs URL && printf '%s' "$URL" | gcloud secrets create coleta-database-url --data-file=- --project "$PROJETO"; unset URL
   gcloud secrets add-iam-policy-binding coleta-database-url --project "$PROJETO" \
     --member="serviceAccount:$CONTA_COLETA" --role=roles/secretmanager.secretAccessor
   ```
3. O Job, com a imagem do passo 4 (uma tarefa, sem nova tentativa: repetir uma coleta paga é decisão humana). Os argumentos padrão só mostram a ajuda; cada execução recebe o comando de verdade:
   ```bash
   gcloud run jobs create coleta --image "$IMAGEM" --region "$REGIAO" --project "$PROJETO" --service-account "$CONTA_COLETA" \
     --tasks 1 --max-retries 0 --task-timeout 3600s --args python,main.py,--help \
     --set-secrets=DATABASE_URL=coleta-database-url:latest,SERPAPI_KEY=coleta-serpapi-key:latest \
     --set-env-vars=BRUTO_GCS_BUCKET=$BUCKET
   ```
   Ao atualizar a imagem, troque `create` por `update` com o novo `--image`.
4. Para o painel disparar o Job, a conta do painel recebe o papel de quem pode rodar o Job com outros argumentos, e o serviço recebe as três variáveis (`COLETA_PROJETO`, `COLETA_REGIAO` e `COLETA_JOB` vão juntas (o nome `CLOUD_RUN_JOB` é reservado pelo Cloud Run); sem nenhuma, o painel roda a coleta no próprio computador):
   ```bash
   gcloud run jobs add-iam-policy-binding coleta --region "$REGIAO" --project "$PROJETO" \
     --member="serviceAccount:${NUMERO}-compute@developer.gserviceaccount.com" --role=roles/run.developer
   gcloud run services update painel --region "$REGIAO" --project "$PROJETO" \
     --update-env-vars=COLETA_PROJETO=$PROJETO,COLETA_REGIAO=$REGIAO,COLETA_JOB=coleta,BRUTO_GCS_BUCKET=$BUCKET
   ```
   O disparo pelo painel está ligado (`EXECUCAO_PAGA_PELO_PAINEL = True` em `config/execucao_paga.py`, decisão de quem pesquisa em 05/12/2026); cada execução ainda exige concessão individual, código de confirmação e os tetos.

**Migração pela nuvem (Job administrativo):** em vez do passo 3 no computador local, as migrações podem rodar num Job próprio do Cloud Run, separado do Job de coleta. Dentro de um Job, a variável `JOB_ADMINISTRATIVO=pg-migrar` (valor exato) libera só o comando `pg-migrar` e recusa todos os outros, inclusive `executar-pedido` e os comandos com `--simulado`; qualquer outro valor recusa tudo. Sem a variável, o Job continua rodando só `executar-pedido` (ou um comando com `--simulado`). Este Job recebe só a URL direta do Neon, sem chaves de API. A variável só limita o que `main.py` aceita: quem pode rodar o Job trocando os argumentos (`roles/run.developer`, ou o papel Editor do projeto) roda qualquer comando com a URL direta, que é a credencial de dono do banco. Por isso a fronteira de verdade é o IAM: só quem pesquisa roda este Job.

1. Uma conta de serviço própria (`migracao@<id-do-projeto>.iam.gserviceaccount.com`, criada no console como a da coleta) e a URL direta como segredo só dela:
   ```bash
   export CONTA_MIGRACAO=migracao@${PROJETO}.iam.gserviceaccount.com
   read -rs URL && printf '%s' "$URL" | gcloud secrets create migracao-database-url --data-file=- --project "$PROJETO"; unset URL
   gcloud secrets add-iam-policy-binding migracao-database-url --project "$PROJETO" \
     --member="serviceAccount:$CONTA_MIGRACAO" --role=roles/secretmanager.secretAccessor
   ```
2. O Job, com a imagem do passo 4 (uma tarefa, sem nova tentativa):
   ```bash
   gcloud run jobs create pg-migrar --image "$IMAGEM" --region "$REGIAO" --project "$PROJETO" --service-account "$CONTA_MIGRACAO" \
     --tasks 1 --max-retries 0 --task-timeout 600s --args python,main.py,pg-migrar,--banco,real \
     --set-secrets=DATABASE_URL_DIRECT=migracao-database-url:latest --set-env-vars=JOB_ADMINISTRATIVO=pg-migrar
   ```
   Ao atualizar a imagem: `gcloud run jobs update pg-migrar --image "$IMAGEM" --region "$REGIAO" --project "$PROJETO"` (a variável e o segredo continuam). Num Job de migração que já existe com outro nome, acrescente a variável com `gcloud run jobs update <nome> --update-env-vars=JOB_ADMINISTRATIVO=pg-migrar --region "$REGIAO" --project "$PROJETO"` e confira que ele não recebe chaves de API.
3. Rodar, um banco por vez, antes de atualizar o painel (o primeiro migra o banco real, esquema `public`; o segundo, o `vies`):
   ```bash
   gcloud run jobs execute pg-migrar --region "$REGIAO" --project "$PROJETO" --wait
   gcloud run jobs execute pg-migrar --region "$REGIAO" --project "$PROJETO" --wait --args python,main.py,pg-migrar,--banco,vies
   ```
   Rodar de novo é seguro: sem migração pendente, o Job só escreve "Esquema PostgreSQL em dia: nenhuma migração pendente." Nunca ponha `JOB_ADMINISTRATIVO` no Job de coleta nem no serviço do painel, e nunca dê papel sobre este Job à conta do painel nem à da coleta. Antes de criar o Job, confira que nenhuma das duas contas tem papel no projeto inteiro (o Editor vem por padrão na conta `-compute` em muitos projetos) e retire o que aparecer:
   ```bash
   gcloud projects get-iam-policy "$PROJETO" --flatten='bindings[].members' --format='table(bindings.role)' \
     --filter="bindings.members:serviceAccount:${NUMERO}-compute@developer.gserviceaccount.com OR bindings.members:serviceAccount:$CONTA_COLETA"
   ```

**Atualizar:** quando o código trouxer migração nova, rode antes o `pg-migrar` do passo 3 ou o Job de migração acima (o painel se recusa a subir com o esquema desatualizado e diz o que falta); depois repita o passo 4. **Voltar atrás:** `gcloud run services update-traffic painel --to-revisions=<revisão anterior>=100 --region "$REGIAO" --project "$PROJETO"` (as revisões aparecem em `gcloud run revisions list --service painel --region "$REGIAO" --project "$PROJETO"`). **Demonstração:** num banco do Neon vazio e migrado, `read -rs DATABASE_URL_DIRECT && export DATABASE_URL_DIRECT && python main.py pg-demo; unset DATABASE_URL_DIRECT` carrega os dados fictícios do `painel-demo`.
