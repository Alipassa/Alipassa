# Comparador de câmbio

Mostra quanto a pessoa recebe em dólar, guarani, peso argentino, peso uruguaio ou boliviano em cada forma de pagamento, já com IOF, margem e
tarifa, e calcula se vale a pena comprar no Paraguai. Abra `index.html` no navegador.

- **Cotações:** No site publicado, o GitHub atualiza nos dias úteis; em outro lugar, rode `python cambio/atualizar.py`.
- **Margens e tarifas:** são exemplos, não preços pesquisados de empresas. O visitante troca pela cotação que viu.
- **Impostos (IOF, cota, cripto):** vieram de sites do setor em dezembro de 2026. Confira em fonte oficial antes de divulgar.
- A página só faz contas: não vende moeda nem recebe dinheiro.

## Colocar no ar (GitHub Pages, grátis)

1. No GitHub: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
2. Leve esta pasta e `.github/workflows/cambio.yml` para a branch padrão (juntando o pull request).
3. Em **Actions → Publicar comparador de câmbio**, espere ficar verde. Endereço: `https://alipassa.github.io/Alipassa/`

Só `cambio/index.html` vai para o site. O GitHub desliga o agendamento após 60 dias sem atividade no repositório; para religar, abra a aba Actions.

## Domínio próprio (opcional)

1. Registre o nome no registro.br.
2. No DNS do domínio, crie um CNAME de `www` para `alipassa.github.io`.
3. Em **Settings → Pages → Custom domain**, digite `www.seudominio.com.br` e marque **Enforce HTTPS**.
