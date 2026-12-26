// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @title Mercsul (DEMONSTRACAO)
/// @notice Token de teste, SEM VALOR e sem lastro. Projeto privado, sem vinculo com o MERCOSUL ou governos.
///         So pode ser criado na rede de teste Sepolia ou em rede local.
contract MercsulDemo {
    string public constant name = "Mercsul DEMO (sem valor)";
    string public constant symbol = "tMCSUL";
    uint8 public constant decimals = 18;

    address public immutable administrador;
    uint256 public totalSupply;
    uint256 public reservaDeclaradaUsd; // ficticia, 18 casas
    uint256 public cotacaoUsd;          // valor de 1 token em US$, 18 casas
    uint256 public cotacaoEm;           // momento da ultima cotacao
    bool public pausado;

    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    event Transfer(address indexed de, address indexed para, uint256 valor);
    event Approval(address indexed dono, address indexed autorizado, uint256 valor);
    event Cotacao(uint256 usd);
    event Reserva(uint256 usd);
    event Pausa(bool pausado);

    error SoAdministrador();
    error SoRedeDeTeste();
    error SemLastro();
    error SaldoInsuficiente();
    error SemAutorizacao();
    error Pausado();
    error EnderecoInvalido();
    error CotacaoInvalida();

    modifier soAdmin() {
        if (msg.sender != administrador) revert SoAdministrador();
        _;
    }

    constructor(uint256 cotacaoInicialUsd) {
        if (block.chainid != 11155111 && block.chainid != 31337) revert SoRedeDeTeste();
        if (cotacaoInicialUsd == 0) revert CotacaoInvalida();
        administrador = msg.sender;
        cotacaoUsd = cotacaoInicialUsd;
        cotacaoEm = block.timestamp;
        emit Cotacao(cotacaoInicialUsd);
    }

    /// @notice Publica o valor da cesta. Variacao maior que 20% por vez e recusada (erro de digitacao).
    function publicarCotacao(uint256 usd) external soAdmin {
        uint256 a = cotacaoUsd;
        if (usd * 100 < a * 80 || usd * 100 > a * 120) revert CotacaoInvalida();
        cotacaoUsd = usd;
        cotacaoEm = block.timestamp;
        emit Cotacao(usd);
    }

    function declararReserva(uint256 usd) external soAdmin {
        reservaDeclaradaUsd = usd;
        emit Reserva(usd);
    }

    function pausar(bool p) external soAdmin {
        pausado = p;
        emit Pausa(p);
    }

    /// @notice Cobertura em pontos-base: 10000 = 100% de lastro.
    function coberturaBps() public view returns (uint256) {
        uint256 divida = totalSupply * cotacaoUsd;
        return divida == 0 ? type(uint256).max : reservaDeclaradaUsd * 1e18 * 10000 / divida;
    }

    /// @notice So emite se a reserva declarada cobrir 100% de todos os tokens.
    function emitir(address para, uint256 valor) external soAdmin {
        if (pausado) revert Pausado();
        if (para == address(0)) revert EnderecoInvalido();
        if ((totalSupply + valor) * cotacaoUsd > reservaDeclaradaUsd * 1e18) revert SemLastro();
        totalSupply += valor;
        balanceOf[para] += valor;
        emit Transfer(address(0), para, valor);
    }

    function queimar(uint256 valor) external {
        if (balanceOf[msg.sender] < valor) revert SaldoInsuficiente();
        balanceOf[msg.sender] -= valor;
        totalSupply -= valor;
        emit Transfer(msg.sender, address(0), valor);
    }

    function transfer(address para, uint256 valor) external returns (bool) {
        _mover(msg.sender, para, valor);
        return true;
    }

    function approve(address autorizado, uint256 valor) external returns (bool) {
        allowance[msg.sender][autorizado] = valor;
        emit Approval(msg.sender, autorizado, valor);
        return true;
    }

    function transferFrom(address de, address para, uint256 valor) external returns (bool) {
        uint256 a = allowance[de][msg.sender];
        if (a < valor) revert SemAutorizacao();
        if (a != type(uint256).max) allowance[de][msg.sender] = a - valor;
        _mover(de, para, valor);
        return true;
    }

    function _mover(address de, address para, uint256 valor) private {
        if (pausado) revert Pausado();
        if (para == address(0)) revert EnderecoInvalido();
        if (balanceOf[de] < valor) revert SaldoInsuficiente();
        balanceOf[de] -= valor;
        balanceOf[para] += valor;
        emit Transfer(de, para, valor);
    }
}
