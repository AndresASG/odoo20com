"""Venezuelan identifiers of the contacts.

The RIF is the tax id of Venezuela: it lives in ``vat`` (core ``VE_RIF``, checked by ``check_vat_ve``). The identity
card (cédula) has no check digit and is not a tax id: it is an additional identifier, ``VE_CI``, as the citizen
numbers of the other Latin American localizations (``EC_DNI``, ``AR_DNI``).
"""
import re

from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__)

VE_CI = 'VE_CI'
PASSPORT = 'PASSPORT'

# Separators typed in a RIF or an identity card (J-12345678-9, V-12.345.678): numbers are stored without them
IDENTIFICATION_SEPARATORS_RE = re.compile(r'[\s.\-]')
# Venezuelan identity card (cedula): V (Venezuelan) or E (foreign resident) and 4 to 8 digits, no check digit
CEDULA_RE = re.compile(r'[VE][0-9]{4,8}')
# A number typed in the tax id that is an identity card: no check digit
UNTYPED_CEDULA_RE = re.compile(r'[VE]?[0-9]{4,8}')
# Letters a RIF starts with
RIF_LETTERS = ('V', 'E', 'J', 'G', 'C', 'P')
# A whole RIF: its letter, 8 digits and the check digit
RIF_RE = re.compile(r'[VEJGCP][0-9]{9}')
# RIF letters of legal entities (companies, government, communal councils); V, E and P are natural persons
COMPANY_RIF_LETTERS = ('J', 'G', 'C')


def compact_identification(number):
    """RIF, identity card or passport in capitals and without separators (J123456789)."""
    return IDENTIFICATION_SEPARATORS_RE.sub('', number or '').upper()


def ve_ci_validate(number):
    """Identity card stored as V (Venezuelan) or E (foreign resident) and 4 to 8 digits. A number typed
    without its letter is Venezuelan. Raises ValueError when it is not an identity card (e.g. a RIF)."""
    number = compact_identification(number)
    if number.isdigit() and len(number) <= 8:
        number = 'V' + number
    if not CEDULA_RE.fullmatch(number):
        raise ValueError(number)
    return number


VE_ADDITIONAL_IDENTIFIERS_METADATA = {
    VE_CI: {
        # After the RIF (no sequence: 100) when both are set
        'sequence': 110,
        'label': _lt('Identity Card (Cédula)'),
        'help': _lt('Identity card of Venezuelans (V) and foreign residents (E): the letter and 4 to 8 digits, '
                    'without check digit. A number with its check digit is a RIF: type it in the Tax ID.'),
        'placeholder': 'V12345678',
        'category': 'CN',
        'validation_function': ve_ci_validate,
        'countries': ['VE'],
    },
}
