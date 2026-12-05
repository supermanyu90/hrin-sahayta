"""The phrasebook shared by the explainer and the disclaimer.

Hand-written translations, not machine translation. Hrin Sahayta has no
separate translation service: Gemini Live hears and speaks the borrower's
language, and every legal sentence the app itself asserts comes from here or
from backend/explainer/phrasebook.json.
"""

from __future__ import annotations

from backend.schemas import Language

PHRASEBOOK: dict[str, dict[Language, str]] = {
    "DISCLAIMER": {
        Language.ENGLISH: (
            "This is information and a draft, not legal advice. Please check your lender on "
            "RBI's official list of registered NBFCs, and show this to a lawyer or a free "
            "legal aid clinic before you file."
        ),
        Language.HINDI: (
            "यह जानकारी और एक मसौदा है, कानूनी सलाह नहीं। कृपया अपने ऋणदाता को आरबीआई की "
            "पंजीकृत एनबीएफसी सूची में जाँच लें, और दाखिल करने से पहले इसे किसी वकील या "
            "मुफ़्त कानूनी सहायता केंद्र को दिखाएँ।"
        ),
        Language.MARATHI: (
            "ही माहिती आणि एक मसुदा आहे, कायदेशीर सल्ला नाही. कृपया आपल्या सावकाराची आरबीआयच्या "
            "नोंदणीकृत एनबीएफसी यादीत तपासणी करा, आणि दाखल करण्यापूर्वी हे वकिलाला किंवा "
            "मोफत कायदेशीर मदत केंद्राला दाखवा."
        ),
        Language.TAMIL: (
            "இது தகவலும் ஒரு வரைவும் மட்டுமே, சட்ட ஆலோசனை அல்ல. உங்கள் கடன் வழங்குநரை "
            "ரிசர்வ் வங்கியின் பதிவு செய்யப்பட்ட NBFC பட்டியலில் சரிபார்க்கவும், தாக்கல் "
            "செய்வதற்கு முன் இதை ஒரு வழக்கறிஞரிடமோ இலவச சட்ட உதவி மையத்திலோ காட்டவும்."
        ),
        Language.TELUGU: (
            "ఇది సమాచారం మరియు ఒక ముసాయిదా మాత్రమే, న్యాయ సలహా కాదు. దయచేసి మీ రుణదాతను "
            "ఆర్‌బీఐ నమోదిత NBFC జాబితాలో తనిఖీ చేయండి, మరియు దాఖలు చేసే ముందు దీన్ని "
            "ఒక న్యాయవాదికి లేదా ఉచిత న్యాయ సహాయ కేంద్రానికి చూపించండి."
        ),
        Language.BHOJPURI: (
            "ई जानकारी आ एगो मसौदा बा, कानूनी सलाह ना ह। कृपया आपन करजा देवे वाला के "
            "आरबीआई के पंजीकृत एनबीएफसी सूची में जाँच लीं, आ दाखिल करे से पहिले एकरा के "
            "कवनो वकील भा मुफ्त कानूनी मदद केंद्र के देखाईं।"
        ),
    }
}
