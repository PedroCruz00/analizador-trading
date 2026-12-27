"""Gráficos del README a partir de los resultados ya cerrados (sin red, sin re-ejecutar nada).

  python docs/graficos.py      # escribe docs/img/<nombre>-claro.png y -oscuro.png

Lee validation_out/, local_model_out/ y jev_eval_out/. Las dos cifras que no están en esos
archivos vienen de documentos sellados y se citan donde se usan.
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "img"

# Paleta validada (dataviz) sobre las superficies de GitHub: slot 1 azul, slot 2 naranja.
THEMES = {
    "claro": {"bg": "#ffffff", "text": "#1f2328", "muted": "#59636e", "grid": "#d8dee4",
              "s1": "#257de0", "s2": "#f47230", "neutral": "#8c959f"},
    "oscuro": {"bg": "#0d1117", "text": "#e6edf3", "muted": "#9198a1", "grid": "#30363d",
               "s1": "#338ced", "s2": "#e76624", "neutral": "#6e7681"},
}


def _load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _axes(t, w=8.0, h=4.2):
    fig, ax = plt.subplots(figsize=(w, h), dpi=160)
    fig.patch.set_facecolor(t["bg"])
    ax.set_facecolor(t["bg"])
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(t["grid"])
    ax.tick_params(colors=t["muted"], labelsize=9, length=0)
    ax.grid(axis="x", color=t["grid"], linewidth=0.6)
    ax.set_axisbelow(True)
    return fig, ax


def _title(fig, t, title, sub):
    fig.text(0.02, 0.97, title, color=t["text"], fontsize=12.5, fontweight="bold", va="top")
    fig.text(0.02, 0.905, sub, color=t["muted"], fontsize=9, va="top")


def _save(fig, name, theme):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / f"{name}-{theme}.png", facecolor=fig.get_facecolor())
    plt.close(fig)


def preregistros(t, theme):
    """Estimación e IC95 de cada prueba pre-registrada frente al umbral fijado antes de mirar."""
    v, m, j = (_load("validation_out/resultado.json"), _load("local_model_out/resultado.json"),
               _load("jev_eval_out/resultado.json"))
    rows = [  # (etiqueta, estimación, IC, veredicto, ¿fantasma?)
        ("Validación momentum_4h\n(motor con fallo, invalidada)", v["resultado_original"]["media_R"],
         v["resultado_original"]["ic95"], "GO falso", True),
        ("Validación momentum_4h\nmedia R por trade, n = %d" % v["resultado"]["n_trades"],
         v["resultado"]["media_R"], v["resultado"]["ic95"], v["resultado"]["veredicto"], False),
        ("Jev (LLM zero-shot)\nΔ tercio alto − bajo, n = %d" % j["n"], j["delta"], j["ic95"],
         j["veredicto"], False),
        ("Modelo local v1\nΔ tercio alto − bajo, n = %d" % m["n"], m["delta"], m["ic95"],
         m["veredicto"], False),
    ]
    fig, ax = _axes(t, h=4.4)
    fig.subplots_adjust(left=0.30, right=0.84, top=0.80, bottom=0.14)
    ax.axvline(0, color=t["muted"], linewidth=0.8)
    ax.axvline(0.05, color=t["s2"], linewidth=1.4, linestyle=(0, (4, 3)))
    ax.text(0.052, len(rows) - 0.45, "umbral fijado\nantes de mirar: +0,05 R", color=t["text"],
            fontsize=8, va="top")
    for i, (label, est, ic, verdict, ghost) in enumerate(reversed(rows)):
        col = t["neutral"] if ghost else t["s1"]
        ax.plot(ic, [i, i], color=col, linewidth=2, solid_capstyle="round",
                linestyle=(0, (2, 2)) if ghost else "-")
        ax.scatter([est], [i], s=70, zorder=3, color=t["bg"] if ghost else col,
                   edgecolors=col, linewidths=2)
        ax.text(max(ic[1], 0.12) + 0.012, i, f"{est:+.3f} R\n{verdict}", color=t["text"],
                fontsize=8.5, va="center", fontweight="normal" if ghost else "bold")
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([r[0] for r in reversed(rows)], color=t["text"], fontsize=8.5)
    ax.set_xlim(-0.12, 0.33)
    ax.set_xlabel("R (múltiplos del riesgo por operación) · barras: IC95 bootstrap por bloques",
                  color=t["muted"], fontsize=8.5)
    _title(fig, t, "Tres pruebas pre-registradas: solo el modelo local supera su umbral",
           "Cada criterio se fijó y selló (hash SHA-256) antes de ver los datos de prueba.")
    _save(fig, "preregistros", theme)


def calibracion(t, theme):
    """Probabilidad que da cada capa frente al acierto real, por deciles."""
    m, j = _load("local_model_out/resultado.json"), _load("jev_eval_out/resultado.json")
    fig, ax = _axes(t, w=8.0, h=4.6)
    fig.subplots_adjust(left=0.09, right=0.80, top=0.80, bottom=0.13)
    ax.grid(axis="y", color=t["grid"], linewidth=0.6)
    ax.plot([0.35, 0.95], [0.35, 0.95], color=t["muted"], linewidth=0.9, linestyle=(0, (3, 3)))
    ax.text(0.80, 0.83, "calibración perfecta", color=t["muted"], fontsize=8, rotation=33)
    for res, col, name in ((m, t["s1"], "Modelo local v1"), (j, t["s2"], "Jev (LLM)")):
        xs = [d["p_media"] for d in res["calibracion_deciles"]]
        ys = [d["acierto"] for d in res["calibracion_deciles"]]
        ax.plot(xs, ys, color=col, linewidth=2, marker="o", markersize=5,
                markeredgecolor=t["bg"], markeredgewidth=1.5)
        ax.text(xs[-1] + 0.012, ys[-1], f"{name}\nAUC {res['auc_acierto']:.3f}", color=t["text"],
                fontsize=8.5, va="center", fontweight="bold")
    ax.set_xlim(0.35, 0.95)
    ax.set_ylim(0.35, 0.95)
    ax.set_xlabel("Probabilidad que da la capa (media por decil)", color=t["muted"], fontsize=8.5)
    ax.set_ylabel("Acierto real", color=t["muted"], fontsize=8.5)
    _title(fig, t, "Jev dice 64–91 % y acierta ~50 %; el modelo local dice lo que pasa",
           f"Deciles sobre el conjunto de prueba. Brier: modelo {m['brier_jev']:.4f}, "
           f"Jev {j['brier_jev']:.4f}, tasa base {j['brier_tasa_base']:.4f} (menor es mejor).")
    _save(fig, "calibracion", theme)


def fallo_motor(t, theme):
    """De dónde salía la ventaja falsa. Fuente: Preregistration.md, registro de cambios 2026-10-25."""
    rows = [("31 % de los trades: entraban\ncuando la operación anterior\ncerraba en esa misma vela", 0.236),
            ("69 % restante", -0.008)]
    fig, ax = _axes(t, h=3.4)
    fig.subplots_adjust(left=0.30, right=0.90, top=0.74, bottom=0.17)
    ax.axvline(0, color=t["muted"], linewidth=0.8)
    for i, (label, r) in enumerate(reversed(rows)):
        ax.barh(i, r, height=0.5, color=t["s1"] if r > 0 else t["neutral"])
        ax.text(r + (0.006 if r >= 0 else -0.006), i, f"{r:+.3f} R", color=t["text"], fontsize=9,
                va="center", ha="left" if r >= 0 else "right", fontweight="bold")
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([r[0] for r in reversed(rows)], color=t["text"], fontsize=8.5)
    ax.set_xlim(-0.06, 0.28)
    ax.set_xlabel("R medio por trade en la validación original", color=t["muted"], fontsize=8.5)
    _title(fig, t, "El motor de backtest miraba el futuro y fabricaba la ventaja",
           "Liberaba el par si la operación anterior cerraba durante la vela de entrada: eso no se sabe al entrar.")
    _save(fig, "fallo-motor", theme)


def costes(t, theme):
    """Coste ida y vuelta en R con stop de 1,5–2 ATR (12 meses; taker 0,05 % + slippage 0,02 %
    por lado). Medido el 2026-10-26 solo con ATR, sin mirar resultados."""
    tfs = ["15m", "1h", "4h"]
    data = {"BTCUSDT": [(0.25, 0.34), (0.12, 0.16), (0.06, 0.08)],
            "ETHUSDT": [(0.19, 0.25), (0.09, 0.12), (0.04, 0.06)]}
    fig, ax = _axes(t, h=3.8)
    ax.grid(axis="x", visible=False)
    ax.grid(axis="y", color=t["grid"], linewidth=0.6)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.76, bottom=0.12)
    w = 0.34
    for k, (sym, col) in enumerate((("BTCUSDT", t["s1"]), ("ETHUSDT", t["s2"]))):
        for i, (lo, hi) in enumerate(data[sym]):
            x = i + (k - 0.5) * (w + 0.03)
            ax.bar(x, hi, width=w, color=col, alpha=0.35)
            ax.bar(x, lo, width=w, color=col)
            ax.text(x, hi + 0.008, f"{lo:.2f}–{hi:.2f}", color=t["text"], fontsize=8, ha="center")
        ax.text(2.55, data[sym][2][1] + 0.10 - k * 0.04, sym, color=col if theme == "oscuro" else t["text"],
                fontsize=8.5, fontweight="bold")
        ax.bar(2.48, 0.012, width=0.04, bottom=data[sym][2][1] + 0.10 - k * 0.04 - 0.002, color=col)
    ax.set_xticks(range(len(tfs)))
    ax.set_xticklabels(tfs, color=t["text"], fontsize=9.5)
    ax.set_ylim(0, 0.39)
    ax.set_xlim(-0.6, 2.95)
    ax.set_ylabel("Coste en R", color=t["muted"], fontsize=8.5)
    _title(fig, t, "Por debajo de 4h los costes se comen cualquier ventaja realista",
           "Coste de ida y vuelta en R (stop de 1,5 a 2 ATR; tramo claro = rango). Por eso la estrategia opera en 4h.")
    _save(fig, "costes", theme)


def main() -> None:
    for theme, t in THEMES.items():
        for fn in (preregistros, calibracion, fallo_motor, costes):
            fn(t, theme)
    print(f"Gráficos en {OUT}")


if __name__ == "__main__":
    main()
