# Comparador de câmbio

Mostra quanto a pessoa recebe em dólar, guarani, peso argentino, peso uruguaio ou boliviano em cada forma de pagamento, já com IOF, margem e
tarifa, e calcula se vale a pena comprar no Paraguai. Abra `index.html` no navegador.

- **Cotações:** a página busca a do dia na Currency API (gratuita, via jsDelivr). Se falhar, usa a última salva no arquivo; para renovar essa, rode `python cambio/atualizar.py`.
- **Margens e tarifas:** são exemplos, não preços pesquisados de empresas. O visitante troca pela cotação que viu.
- **Impostos (IOF, cota, cripto):** vieram de sites do setor em dezembro de 2026. Confira em fonte oficial antes de divulgar.
- A página só faz contas: não vende moeda nem recebe dinheiro.

## Colocar no ar (Netlify, grátis)

1. Crie a conta em https://app.netlify.com/signup e abra https://app.netlify.com/drop
2. Envie um zip com o `index.html`. O site recebe um endereço `algumacoisa.netlify.app`.
3. Troque o nome nas configurações do projeto.

Para atualizar a página, envie o zip novo na aba **Deploys** do mesmo projeto. As cotações não precisam de novo envio.
