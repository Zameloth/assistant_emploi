"""PROTOTYPE jetable : pré-remplit un formulaire d'ATS dans le Chromium de Neko, sans jamais l'envoyer.

    remplir.py <url>        Greenhouse ou Lever : remplit, uploade le CV, puis se déconnecte
    remplir.py --detection  ouvre des pages de test anti-bot, puis se détache
"""

import sys
import time

from playwright.sync_api import sync_playwright

# Identité fictive : le formulaire n'est jamais soumis.
CANDIDAT = {
    "prenom": "Prototype",
    "nom": "Test",
    "email": "prototype@example.com",
    "telephone": "+33600000000",
    "linkedin": "https://www.linkedin.com/in/prototype-test",
    "cv": "/dossiers/cv_PROTOTYPE.pdf",
}

PAGES_DETECTION = [
    "https://bot.sannysoft.com/",
    "https://www.google.com/recaptcha/api2/demo",
    "https://abrahamjuliot.github.io/creepjs/",
]


def remplir_greenhouse(page):
    # Le CV d'abord : son upload déclenche un auto-remplissage qui écrase les champs déjà saisis.
    page.locator("input[type=file]#resume").set_input_files(CANDIDAT["cv"])
    page.wait_for_timeout(3000)
    page.locator("#first_name").fill(CANDIDAT["prenom"])
    page.locator("#last_name").fill(CANDIDAT["nom"])
    page.locator("#email").fill(CANDIDAT["email"])
    page.locator("#phone").fill(CANDIDAT["telephone"])
    page.locator("#first_name").scroll_into_view_if_needed()


def remplir_lever(page):
    page.locator("input[name=name]").fill(f"{CANDIDAT['prenom']} {CANDIDAT['nom']}")
    page.locator("input[name=email]").fill(CANDIDAT["email"])
    page.locator("input[name=phone]").fill(CANDIDAT["telephone"])
    linkedin = page.locator("input[name='urls[LinkedIn]']")
    if linkedin.count():
        linkedin.fill(CANDIDAT["linkedin"])
    page.locator("input[type=file][name=resume]").set_input_files(CANDIDAT["cv"])


def nouvel_onglet(browser, contexte, url):
    # new_page() plante sur le contexte par défaut du Chromium de Neko : on passe par CDP.
    with contexte.expect_page() as info:
        browser.new_browser_cdp_session().send("Target.createTarget", {"url": "about:blank"})
    page = info.value
    page.goto(url, wait_until="domcontentloaded")
    return page


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    with sync_playwright() as p:
        t0 = time.monotonic()
        browser = p.chromium.connect_over_cdp("http://localhost:9222")
        contexte = browser.contexts[0]  # le profil persistant de Neko, pas un contexte jetable

        if arg == "--detection":
            for url in PAGES_DETECTION:
                nouvel_onglet(browser, contexte, url)
            print("Pages de test ouvertes, puis CDP détaché : c'est l'état dans lequel Théo soumet.")
            return

        page = nouvel_onglet(browser, contexte, arg)
        if "greenhouse" in page.url:
            remplir_greenhouse(page)
        elif "lever.co" in page.url:
            remplir_lever(page)
        else:
            sys.exit(f"ATS non géré par le prototype : {page.url}")
        page.bring_to_front()
        print(f"Pré-rempli en {time.monotonic() - t0:.1f} s. Arrêt avant l'envoi : à Théo de vérifier et de soumettre.")
        # Pas de browser.close() : on se détache, la page reste ouverte dans Neko.


if __name__ == "__main__":
    main()
