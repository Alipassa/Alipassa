# Mercsul — demonstração (sem valor real)

Moeda de teste cotada por uma cesta das moedas de Brasil, Argentina, Paraguai, Uruguai e Bolívia.
**Não está à venda e não tem vínculo com o MERCOSUL nem com governos.** A Venezuela está suspensa do bloco e ficou fora.

| Arquivo | O que é |
| --- | --- |
| `index.html` | site; abra com dois cliques no navegador |
| `MercsulDemo.sol` | token; só nasce na rede de teste Sepolia ou em rede local |
| `teste.js` | testes do token: `npm i solc@0.8.28 ganache ethers && node teste.js` |

## Como o valor é calculado

1 token valia US$ 1,00 em 07/01/2022. Nesse dia, o dólar foi dividido entre as moedas conforme o peso de cada uma, e as quantidades ficaram
fixas. O valor de hoje é a soma dessas quantidades. Somar as cotações e dividir por cinco não funcionaria: 1 guarani e 1 real têm escalas
muito diferentes.

## Resultado de 07/01/2022 a 25/12/2026

| Pesos | Em dólar | Em reais hoje |
| --- | --- | --- |
| Média igual (20 % cada) | −21,9 % | R$ 4,41 |
| Tamanho da economia (pesos aproximados) | −19,0 % | R$ 4,57 |
| Sem Argentina e Bolívia | +8,3 % | R$ 6,11 |

Taxas de referência do Yahoo, semanais, sem juros. O câmbio paralelo não está incluído.

## Limites

A reserva no token é só um número declarado pelo administrador: nada comprova que o dinheiro existe. O contrato não passou por auditoria.
Antes de qualquer uso com dinheiro real seriam necessários outro nome, empresa, advogado, autorização do Banco Central e auditoria.
