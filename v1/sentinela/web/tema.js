/* Tema da tela: automático (segue o sistema), claro ou escuro. Carregado no <head>, antes do CSS desenhar, para a
   página não piscar no tema errado. A escolha fica no navegador; sem localStorage, vale o automático. O arquivo não
   cria nome global: app.js, problemas.js e coletas.js dividem o escopo global. */
(() => {
  const CHAVE = "sentinela-tema";
  const OPCOES = ["auto", "claro", "escuro"];
  const sistemaEscuro = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  const lerEscolha = () => {
    try {
      const valor = localStorage.getItem(CHAVE);
      return OPCOES.includes(valor) ? valor : "auto";
    } catch (e) {
      return "auto";
    }
  };

  const aplicar = (escolha) => {
    const escuro = escolha === "escuro" || (escolha === "auto" && sistemaEscuro && sistemaEscuro.matches);
    document.documentElement.dataset.tema = escuro ? "escuro" : "claro";
    document.documentElement.dataset.temaEscolha = escolha;
    document.querySelectorAll("[data-tema-opcao]").forEach((botao) => {
      botao.setAttribute("aria-pressed", String(botao.dataset.temaOpcao === escolha));
    });
  };

  aplicar(lerEscolha());
  if (sistemaEscuro && sistemaEscuro.addEventListener) {
    sistemaEscuro.addEventListener("change", () => aplicar(lerEscolha()));
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-tema-opcao]").forEach((botao) => {
      botao.addEventListener("click", () => {
        const escolha = botao.dataset.temaOpcao;
        try {
          if (escolha === "auto") localStorage.removeItem(CHAVE);
          else localStorage.setItem(CHAVE, escolha);
        } catch (e) {
          /* sem localStorage, a escolha vale só até recarregar */
        }
        aplicar(escolha);
      });
    });
    aplicar(lerEscolha());
  });
})();
