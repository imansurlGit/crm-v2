"""Génère le document d'exemple utilisé pour toutes les pièces de la démo :
un devis IMAN d'une page, sur le papier à en-tête de l'agence."""
import sys
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROUGE = colors.HexColor("#9b1c1c")
GRIS = colors.HexColor("#5f6368")
CLAIR = colors.HexColor("#f4f1ec")

LIGNES = [
    ("AGA", "Conception graphique — charte et déclinaisons de la campagne", 1, 850_000),
    ("IMP", "Impression affiches A2 quadri, papier couché 135 g", 500, 1_200),
    ("RES'O", "Affichage urbain 4×3 — 10 faces, 2 semaines (Niamey)", 10, 320_000),
    ("RM", "Spot radio 30 s — production et diffusion (3 stations, 2 semaines)", 1, 1_450_000),
    ("MOP", "Animation en points de vente — 6 sites, 4 samedis", 24, 45_000),
]


def fcfa(n):
    return f"{n:,.0f}".replace(",", " ") + " FCFA"


def generer(sortie, entete):
    c = canvas.Canvas(sortie, pagesize=A4)
    L, H = A4
    c.setTitle("Devis DV-2026-0412 — IMAN")
    c.setAuthor("IMAN SURL")

    # En-tête de l'agence
    largeur = L - 30 * mm
    c.drawImage(entete, 15 * mm, H - 15 * mm - largeur * 160 / 1440, width=largeur, height=largeur * 160 / 1440,
                preserveAspectRatio=True, mask="auto")
    y = H - 50 * mm

    # Titre + références
    c.setFillColor(ROUGE); c.setFont("Helvetica-Bold", 22)
    c.drawString(20 * mm, y, "DEVIS")
    c.setFillColor(GRIS); c.setFont("Helvetica", 9.5)
    c.drawString(20 * mm, y - 6 * mm, "N° DV-2026-0412")
    c.drawString(20 * mm, y - 11 * mm, "Niamey, le 21 octobre 2026  ·  valable 30 jours")

    # Bloc client
    bx, bw, bh = L - 20 * mm - 78 * mm, 78 * mm, 30 * mm
    c.setFillColor(CLAIR); c.roundRect(bx, y - 22 * mm, bw, bh, 2 * mm, stroke=0, fill=1)
    c.setFillColor(GRIS); c.setFont("Helvetica", 8); c.drawString(bx + 5 * mm, y + 3 * mm, "CLIENT")
    c.setFillColor(colors.black); c.setFont("Helvetica-Bold", 11); c.drawString(bx + 5 * mm, y - 3 * mm, "Sahel Agro SA")
    c.setFont("Helvetica", 9)
    for i, t in enumerate(["À l'attention de M. Moussa Garba", "Directeur commercial", "Zone industrielle, Niamey"]):
        c.drawString(bx + 5 * mm, y - (8.5 + 4.5 * i) * mm, t)

    # Objet
    y -= 36 * mm
    c.setFont("Helvetica-Bold", 10); c.setFillColor(colors.black)
    c.drawString(20 * mm, y, "Objet :")
    c.setFont("Helvetica", 10)
    c.drawString(34 * mm, y, "Campagne de lancement « Jus Baobab » — dispositif 360° (novembre 2026)")

    # Tableau des prestations
    y -= 9 * mm
    cols = [20 * mm, 36 * mm, 128 * mm, 146 * mm, 168 * mm, L - 20 * mm]
    c.setFillColor(ROUGE); c.rect(cols[0], y - 2.5 * mm, cols[-1] - cols[0], 8 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white); c.setFont("Helvetica-Bold", 8.5)
    for x, t, droite in [(cols[0] + 2 * mm, "MÉTIER", False), (cols[1] + 2 * mm, "DÉSIGNATION", False),
                         (cols[3] - 2 * mm, "QTÉ", True), (cols[4] - 2 * mm, "P.U.", True), (cols[5] - 2 * mm, "MONTANT", True)]:
        (c.drawRightString if droite else c.drawString)(x, y, t)
    y -= 9 * mm
    total = 0
    for i, (metier, designation, qte, pu) in enumerate(LIGNES):
        montant = qte * pu; total += montant
        if i % 2:
            c.setFillColor(CLAIR); c.rect(cols[0], y - 3 * mm, cols[-1] - cols[0], 9 * mm, stroke=0, fill=1)
        c.setFillColor(ROUGE); c.setFont("Helvetica-Bold", 8.5); c.drawString(cols[0] + 2 * mm, y, metier)
        c.setFillColor(colors.black); c.setFont("Helvetica", 8.5); c.drawString(cols[1] + 2 * mm, y, designation)
        c.drawRightString(cols[3] - 2 * mm, y, f"{qte:,}".replace(",", " "))
        c.drawRightString(cols[4] - 2 * mm, y, f"{pu:,}".replace(",", " "))
        c.drawRightString(cols[5] - 2 * mm, y, f"{montant:,}".replace(",", " "))
        y -= 9 * mm
    c.setStrokeColor(colors.HexColor("#dddddd")); c.line(cols[0], y + 5 * mm, cols[-1], y + 5 * mm)

    # Totaux
    remise = round(total * 0.05)
    ht = total - remise
    tva = round(ht * 0.19)
    y -= 3 * mm
    for libelle, valeur, gras in [("Total brut", total, False), ("Remise commerciale (5 %)", -remise, False),
                                  ("Total HT", ht, True), ("TVA 19 %", tva, False)]:
        c.setFont("Helvetica-Bold" if gras else "Helvetica", 9.5); c.setFillColor(colors.black)
        c.drawRightString(cols[3] + 2 * mm, y, libelle); c.drawRightString(cols[5] - 2 * mm, y, fcfa(valeur))
        y -= 6 * mm
    c.setFillColor(ROUGE); c.rect(104 * mm, y - 3.5 * mm, cols[5] - 104 * mm, 9 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white); c.setFont("Helvetica-Bold", 11)
    c.drawRightString(cols[3] + 2 * mm, y, "TOTAL TTC"); c.drawRightString(cols[5] - 2 * mm, y, fcfa(ht + tva))

    # Conditions
    y -= 18 * mm
    c.setFillColor(colors.black); c.setFont("Helvetica-Bold", 9.5); c.drawString(20 * mm, y, "Conditions")
    c.setFont("Helvetica", 8.8); c.setFillColor(GRIS)
    for t in ["• Acompte de 50 % à la commande, solde à la livraison.",
              "• Délai de réalisation : 3 semaines après validation du BAT et réception de l'acompte.",
              "• Les visuels sont soumis au client pour validation (BAT) avant toute impression ou diffusion.",
              "• Paiement par virement ou chèque à l'ordre d'IMAN SURL."]:
        y -= 5.5 * mm; c.drawString(20 * mm, y, t)

    # Signatures
    y -= 20 * mm
    for x, titre, sous in [(20 * mm, "Pour IMAN", "Le chargé de clientèle"), (L / 2 + 10 * mm, "Bon pour accord", "Date, cachet et signature du client")]:
        c.setFillColor(colors.black); c.setFont("Helvetica-Bold", 9.5); c.drawString(x, y, titre)
        c.setFont("Helvetica", 8.5); c.setFillColor(GRIS); c.drawString(x, y - 5 * mm, sous)
        c.setStrokeColor(colors.HexColor("#cccccc")); c.roundRect(x, y - 30 * mm, 75 * mm, 22 * mm, 2 * mm)

    # Pied de page
    c.setStrokeColor(ROUGE); c.setLineWidth(1.2); c.line(20 * mm, 18 * mm, L - 20 * mm, 18 * mm)
    c.setFont("Helvetica", 7.5); c.setFillColor(GRIS)
    c.drawCentredString(L / 2, 13 * mm, "IMAN SURL  ·  BP 1072 Niamey — Niger  ·  Dépasser vos limites")
    c.setFont("Helvetica-Oblique", 7); c.drawCentredString(L / 2, 9 * mm, "Document d'exemple — données de démonstration du CRM IMAN")
    c.showPage(); c.save()


if __name__ == "__main__":
    generer(sys.argv[1], sys.argv[2])
