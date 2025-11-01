import sys
from PyQt5.QtWidgets import QApplication
from sapflow.gui import SapFlowApp

def excepthook(exc_type, exc_value, exc_tb):
    # Journaliser toute exception non interceptée
    try:
        import logging
        logger = logging.getLogger("sapflow")
        if not logger.handlers:
            fh = logging.FileHandler("sapflow_debug.log", encoding='utf-8')
            fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
            fh.setFormatter(fmt)
            logger.addHandler(fh)
            logger.setLevel(logging.ERROR)
        import traceback
        logger.error("Exception non interceptée", exc_info=(exc_type, exc_value, exc_tb))
    except Exception:
        pass
    # Optionnel: informer l'utilisateur avec un message console
    print("Une erreur non interceptée est survenue. Voir sapflow_debug.log pour les détails.")

if __name__ == '__main__':
    sys.excepthook = excepthook
    app = QApplication(sys.argv)
    window = SapFlowApp()
    window.show()
    sys.exit(app.exec_())
