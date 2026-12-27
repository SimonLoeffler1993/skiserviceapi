from app.models.kunde import SkiKunde
from app.models.materialschuh import VerleihSchuhHersteller, VerleihSchuhModell, EigenSchuh
from app.models.materialski import VerleihSkiHersteller, VerleihSkiModell, SkiArt, EigenSki
from app.models.materialstock import Skistock
from app.models.ort import Ort
from app.models.quittung import Quittung
from app.models.saison import Saison
from app.models.saisonverleih import SkiSaisonverleihPreise, SaisonVerleihMaterial, SaisonVerleih
from app.models.skiservice import Ski, Auftrag, AuftragNummer
from app.models.skiservicepreise import SkiServicePreise
from app.models.einstellung import Einstellung
from app.models.bindungsdaten import Bindungsdaten
from app.models.handware import Handware
from app.models.checkin_schluessel import CheckinSchluessel
from app.models.mailvorlage import MailVorlage
from app.models.materialskiservice import VerleihSkiService
from app.models.mailprotokoll import MailProtokoll
from app.models.benutzer import Benutzer, Geraetesitzung, Bedienersitzung, Geraeteschluessel
from app.models.ereignis import Ereignis
from app.models.rechte import Rolle, RolleRecht, Gruppe, GruppeRolle, BenutzerGruppe
from app.models.posconnector import PosConnector
from app.models.analyse import Analyse
