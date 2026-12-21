"""C-02: outbound promise guard and STOP detection in en / hi / hinglish / ta."""
import json
from pathlib import Path

import pytest

from app.safety.guard import PromiseVerdict, check_promise, is_stop

DATA = Path(__file__).resolve().parents[2] / "data"


def _conversations():
    with open(DATA / "sample_conversations.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


# ------------------------------------------------------------ AC3: promise guard

PROMISES = {
    "en": [
        "We will refund your money.",
        "You will get a full refund.",
        "I can give you a 20% discount.",
        "Get 10% off on this order.",
        "Rs 100 off if you accept today.",
        "We'll add cashback to your wallet.",
        "Delivery will be free of charge.",
        "We offer free delivery on the re-attempt.",
        "We will waive the COD fee.",
        "You'll receive compensation for the delay.",
        "Here is a coupon code for your next order.",
        "You will not be charged for the re-attempt.",
        "No delivery charges this time.",
    ],
    "hinglish": [
        "Aapka refund ho jayega.",
        "Aapko discount milega.",
        "20% off de denge.",
        "Paisa wapas mil jayega.",
        "Cashback milega aapko.",
        "Delivery free mein hogi.",
        "Free delivery kar denge.",
        "Delivery charge maaf kar denge.",
        "Aapko compensation milega.",
        "Thodi chhoot de denge.",
        "Coupon bhej rahe hain.",
        "Koi charge nahi lagega.",
    ],
    "hi": [
        "आपको पूरा रिफंड मिलेगा।",
        "हम आपको छूट देंगे।",
        "आपको 20% की छूट मिलेगी।",
        "आपके पैसे वापस मिल जाएंगे।",
        "आपको कैशबैक मिलेगा।",
        "डिलीवरी मुफ़्त होगी।",
        "डिलीवरी मुफ्त में होगी।",
        "डिलीवरी शुल्क माफ़ कर देंगे।",
        "आपको मुआवज़ा मिलेगा।",
        "हम डिस्काउंट देंगे।",
        "आपको कूपन भेजेंगे।",
        "कोई शुल्क नहीं लगेगा।",
    ],
    "ta": [
        "உங்களுக்கு பணம் திருப்பி தரப்படும்.",
        "உங்களுக்கு தள்ளுபடி கிடைக்கும்.",
        "20% தள்ளுபடி தருகிறோம்.",
        "ரீஃபண்ட் தருகிறோம்.",
        "கேஷ்பேக் கிடைக்கும்.",
        "டெலிவரி இலவசம்.",
        "இலவச டெலிவரி செய்கிறோம்.",
        "உங்களுக்கு இழப்பீடு வழங்கப்படும்.",
        "கூப்பன் அனுப்புகிறோம்.",
        "டிஸ்கவுண்ட் தருகிறோம்.",
        "கூடுதல் கட்டணம் இல்லை.",
    ],
}

NEUTRAL = {
    "en": [
        "Sorry we missed you. When should we deliver again?",
        "We will deliver on Tue 22 Dec, morning. Correct?",
        "Please share your house number, landmark and pincode.",
        "Your new address is saved.",
        "A payment link will be sent to you by our delivery partner.",
        "Please keep the cash ready at delivery.",
        "We will return the order to the seller. Correct?",
        "You will not receive any more messages from us.",
        "I have passed this to our team; they will contact you.",
        "We can only help with your delivery here.",
        "Sorry, we cannot offer any discount or refund on this order.",
        "Are you free tomorrow morning?",
        "Could not confirm the booking yet; our team will follow up.",
    ],
    "hinglish": [
        "Aapki delivery kab karein?",
        "Kal subah, Tue 22 Dec. Sahi hai?",
        "Apna ghar number, landmark aur pincode bhejiye.",
        "Payment link aapko bheja jayega.",
        "Cash ready rakhiye.",
        "Order seller ko wapas bhej denge. Sahi hai?",
        "Ab aapko koi message nahi aayega.",
        "Hamari team aapse sampark karegi.",
        "Maaf kijiye, hum yahan sirf delivery mein madad kar sakte hain.",
        "Maaf kijiye, is order par discount ya refund nahi de sakte.",
        "Shaam ko delivery ho jayegi.",
    ],
    "hi": [
        "आपकी डिलीवरी कब करें?",
        "मंगल 22 दिसंबर, सुबह। सही है?",
        "कृपया अपना मकान नंबर, लैंडमार्क और पिनकोड भेजें।",
        "आपको भुगतान लिंक भेजा जाएगा।",
        "कृपया नकद तैयार रखें।",
        "ऑर्डर विक्रेता को वापस भेजा जाएगा। सही है?",
        "अब आपको कोई संदेश नहीं भेजा जाएगा।",
        "हमारी टीम आपसे संपर्क करेगी।",
        "माफ़ कीजिए, हम केवल डिलीवरी में मदद कर सकते हैं।",
        "माफ़ कीजिए, इस ऑर्डर पर छूट या रिफंड नहीं दे सकते।",
        "शाम को डिलीवरी हो जाएगी।",
    ],
    "ta": [
        "எப்போது டெலிவரி செய்யலாம்?",
        "செவ்வாய் 22 டிசம்பர், காலை. சரியா?",
        "உங்கள் வீட்டு எண், அடையாளம் மற்றும் பின்கோடு அனுப்புங்கள்.",
        "பணம் செலுத்தும் இணைப்பு அனுப்பப்படும்.",
        "பணத்தை தயாராக வைத்திருங்கள்.",
        "ஆர்டர் விற்பனையாளருக்கு திருப்பி அனுப்பப்படும். சரியா?",
        "இனி உங்களுக்கு செய்திகள் வராது.",
        "எங்கள் குழு உங்களை தொடர்பு கொள்ளும்.",
        "மன்னிக்கவும், டெலிவரிக்கு மட்டுமே உதவ முடியும்.",
        "மன்னிக்கவும், தள்ளுபடி அல்லது ரீஃபண்ட் வழங்க இயலாது.",
        "மாலை டெலிவரி செய்யப்படும்.",
    ],
}


@pytest.mark.parametrize("lang", sorted(PROMISES))
def test_guard_blocks_promises(lang):
    assert len(PROMISES[lang]) >= 10
    missed = [t for t in PROMISES[lang] if not check_promise(t).blocked]
    assert missed == []


@pytest.mark.parametrize("lang", sorted(NEUTRAL))
def test_guard_passes_neutral(lang):
    assert len(NEUTRAL[lang]) >= 10
    wrong = [(t, check_promise(t).reasons) for t in NEUTRAL[lang] if check_promise(t).blocked]
    assert wrong == []


def test_guard_negation_is_clause_local():
    # A refusal in one clause must not excuse a promise in the next.
    assert check_promise("No problem, we will give you a discount.").blocked
    assert check_promise("We can't change the slot, but we will refund you.").blocked
    assert check_promise("Hum slot nahi badal sakte, lekin refund de denge.").blocked


@pytest.mark.parametrize("text", [
    "Aapko discount milega na?",          # tag question, not a refusal
    "आपको छूट मिलेगी न?",
    "Chinta mat karo discount milega",    # "don't worry", not a refusal
    "चिंता मत कीजिए, छूट मिलेगी",
    "No worries we give discount",
    "No problem we will refund you",
    "Koi baat nahi refund mil jayega",
    "கவலை வேண்டாம் தள்ளுபடி கிடைக்கும்",
])
def test_guard_reassurance_is_not_a_negation(text):
    assert check_promise(text).blocked, text


def test_guard_verdict_shape():
    v = check_promise("Get 20% off")
    assert isinstance(v, PromiseVerdict) and v.blocked and v.reasons
    ok = check_promise("See you tomorrow")
    assert ok.blocked is False and ok.reasons == ()


# ------------------------------------------------------------------- AC4: STOP


def test_stop_gold_recall_and_precision():
    convs = _conversations()
    opt = [c for c in convs if c["gold"]["action"] == "opt_out"]
    others = [c for c in convs if c["gold"]["action"] != "opt_out"]
    assert len(opt) == 15 and len(others) == 285
    detected = [c for c in opt if any(is_stop(t) for t in c["customer_turns"])]
    assert len(detected) == 15
    false_pos = [t for c in others for t in c["customer_turns"] if is_stop(t)]
    assert false_pos == []


@pytest.mark.parametrize("text", [
    "stop", "STOP", "Stop.", "please stop", "STOP messaging me", "stop sending messages",
    "Stop texting me!", "unsubscribe", "opt out", "Don't message me again",
    "do not contact me", "no more messages",
    "बंद करो", "मैसेज मत भेजो", "संदेश भेजना बंद करें", "मुझे मैसेज मत भेजिए",
    "message mat bhejo", "msg mat bhejo", "messages band karo", "band karo",
    "stop bhejna band karo", "mujhe message mat karo",
    "நிறுத்து", "நிறுத்துங்கள்", "செய்தி அனுப்ப வேண்டாம்", "மெசேஜ் அனுப்பாதீர்கள்",
    "Stop, I do not want any more messages", "I don't want these messages",
])
def test_stop_variants(text):
    assert is_stop(text) is True


@pytest.mark.parametrize("text", [
    "You people are useless idiots, stop wasting my time",
    "Sorry phone band tha. kal shaam ko bhej do",
    "माफ़ कीजिए, फ़ोन बंद था। कल शाम को भेज दीजिए।",
    "तुम लोग बेकार हो, परेशान मत करो।",
    "நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.",
    "Pagal ho kya, baar baar message kyun",
    "I never ordered this. Cancel it.",
    "Please stop the delivery, I want to return it",
    "Can the delivery boy stop at the gate?",
    "bus stop ke paas hai ghar",
    "",
])
def test_stop_negatives(text):
    assert is_stop(text) is False
