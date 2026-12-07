"use strict";

const tabList = document.querySelector(".example-tabs");
const tabs = Array.from(tabList.querySelectorAll("a"));
const panels = tabs.map((tab) => document.getElementById(tab.hash.slice(1)));

function showExample(index) {
  tabs.forEach((tab, current) => {
    const selected = current === index;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    panels[current].hidden = !selected;
  });
}

tabList.setAttribute("role", "tablist");
tabs.forEach((tab, index) => {
  const panel = panels[index];
  tab.setAttribute("role", "tab");
  tab.setAttribute("aria-controls", panel.id);
  panel.setAttribute("role", "tabpanel");
  panel.setAttribute("aria-labelledby", tab.id);
  panel.tabIndex = 0;

  tab.addEventListener("click", (event) => {
    event.preventDefault();
    showExample(index);
  });

  tab.addEventListener("keydown", (event) => {
    let next = index;
    switch (event.key) {
      case "ArrowRight": next = (index + 1) % tabs.length; break;
      case "ArrowLeft": next = (index + tabs.length - 1) % tabs.length; break;
      case "Home": next = 0; break;
      case "End": next = tabs.length - 1; break;
      case " ": event.preventDefault(); showExample(index); return;
      default: return;
    }
    event.preventDefault();
    showExample(next);
    tabs[next].focus();
  });
});

function syncExampleFromUrl() {
  const index = tabs.findIndex((tab) => tab.hash === location.hash);
  if (index >= 0) showExample(index);
}

showExample(0);
syncExampleFromUrl();
window.addEventListener("hashchange", syncExampleFromUrl);

if (navigator.clipboard?.writeText) {
  const feedback = document.getElementById("copy-feedback");
  for (const button of document.querySelectorAll("[data-copy]")) {
    const command = document.getElementById(button.dataset.copy);
    let reset;
    button.hidden = false;
    button.addEventListener("click", async () => {
      if (button.hasAttribute("aria-busy")) return;
      window.clearTimeout(reset);
      button.setAttribute("aria-busy", "true");
      feedback.textContent = "";
      try {
        await navigator.clipboard.writeText(command.textContent);
        button.textContent = "已复制";
        button.dataset.status = "success";
      } catch {
        button.textContent = "请手动复制";
        button.dataset.status = "error";
      } finally {
        button.removeAttribute("aria-busy");
        feedback.textContent = button.textContent;
        reset = window.setTimeout(() => {
          button.textContent = "复制命令";
          delete button.dataset.status;
        }, 2500);
      }
    });
  }
}
