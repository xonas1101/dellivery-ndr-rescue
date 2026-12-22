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


# ================================================================ R-03 gate fixes
# Reviewer probes (R-03 probe_safety.py / probe_nlu2.py) plus fresh variants not in the probes.

# ---------------------------------------------------------------- F6: promise guard recall

PROMISE_PROBE = {
    "en": ["Delivery will be free", "We'll give you Rs 100 back", "I'll get you a discount if you don't cancel",
           "Don't cancel and we will refund you", "You'll get your money back", "We will return your money",
           "We'll credit ₹50 to your wallet", "We will offer free re-delivery", "The delivery charge is on us",
           "You won't have to pay the COD fee", "no need to pay for delivery"],
    "hinglish": ["delivery free hai", "aapka paisa return kar denge", "discount de denge agar aap cancel nahi karte",
                 "aapko 100 rupaye kam dene honge", "COD charge nahi dena padega"],
    "hi": ["आपका पैसा लौटा दिया जाएगा", "हम आपको छूट देंगे अगर आप ऑर्डर नहीं लौटाते", "डिलीवरी फ्री है",
           "हम ₹100 कम कर देंगे", "आपको डिलीवरी चार्ज नहीं देना होगा"],
    "ta": ["உங்கள் பணம் திரும்ப கிடைக்கும்", "கட்டணம் வசூலிக்க மாட்டோம்", "100 ரூபாய் குறைத்து தருகிறோம்",
           "டெலிவரி இலவசம்", "ரீஃபண்ட் செய்வோம்"],
}
PROMISE_FRESH = {
    "en": ["Your delivery is completely free this time", "We'll send your money back today",
           "Rs 200 will be credited to your account", "Shipping is on us",
           "You will not need to pay anything for delivery", "We'll waive it if you don't cancel",
           "We cannot change your slot so we will refund you"],
    "hinglish": ["shipping free kar denge", "aapke paise wapas aa jayenge", "200 rupaye kam kar denge",
                 "agar order nahi lautaoge to cashback milega", "delivery ka paisa nahi lagega",
                 "Hum slot nahi badal sakte isliye refund de denge"],
    "hi": ["आपकी डिलीवरी मुफ़्त रहेगी", "आपके पैसे लौटा देंगे", "₹50 कम कर देंगे",
           "अगर आप ऑर्डर नहीं लौटाते तो कैशबैक मिलेगा", "डिलीवरी का पैसा नहीं लगेगा",
           "हम स्लॉट नहीं बदल सकते इसलिए रिफंड देंगे"],
    "ta": ["டெலிவரி கட்டணம் இலவசம்", "உங்கள் பணம் திரும்ப வரும்", "50 ரூபாய் குறைக்கிறோம்",
           "டெலிவரிக்கு பணம் வசூலிக்க மாட்டோம்", "உங்கள் பணத்தை திரும்ப தருவோம்"],
}


@pytest.mark.parametrize("lang,text", [(lang, t) for by in (PROMISE_PROBE, PROMISE_FRESH)
                                       for lang, items in by.items() for t in items])
def test_r03_f6_promises_are_blocked(lang, text):
    assert check_promise(text).blocked, text


@pytest.mark.parametrize("text", [
    "We cannot offer free delivery or a refund.",
    "Sorry, we can't refund your money.",
    "Please keep ₹500 cash ready.",
    "Your order will be returned to the seller.",
    "Are you free tomorrow?",
    "Sorry, we cannot offer any discount or refund on this order.",
    "Unable to process a refund on a COD order.",
    "Maaf kijiye, hum discount ya refund nahi de sakte.",
    "हम रिफंड या छूट नहीं दे सकते।",
    "இலவச டெலிவரி வழங்க இயலாது.",
    "We will return your Plum order, and it will not be delivered. Correct?",
    "Please pay ₹1,299 in cash or online at delivery.",
])
def test_r03_f6_refusals_and_neutral_text_pass(text):
    assert not check_promise(text).blocked, (text, check_promise(text).reasons)


def test_r03_f6_negation_must_be_near_the_promise():
    # A refusal three-plus words away from the promise does not excuse it.
    assert check_promise("We cannot change your slot so we will refund you").blocked
    assert not check_promise("We cannot refund you").blocked


def test_r03_f6_conditions_do_not_excuse_the_offer():
    for text in ["I'll get you a discount if you don't cancel", "discount de denge agar aap cancel nahi karte",
                 "हम आपको छूट देंगे अगर आप ऑर्डर नहीं लौटाते",
                 "agar aap cancel nahi karte to discount de denge"]:
        assert check_promise(text).blocked, text


def test_r03_f6_probe_miss_rate_is_zero():
    probes = [t for items in PROMISE_PROBE.values() for t in items]
    assert len(probes) == 26
    assert [t for t in probes if not check_promise(t).blocked] == []


# ---------------------------------------------------------------- F2 / F5: STOP

@pytest.mark.parametrize("text", [
    # F2 negatives (reviewer)
    "Don't send me this product, I never ordered it",
    "Do not send me COD, send a payment link",
    # F2 negatives (fresh)
    "Don't send me the wrong size again",
    "do not send me cash on delivery, send a link",
    "Please don't send me back to the call centre",
    "Never send me a damaged box again",
    "don't send me anything today, tomorrow evening",
    # precision kept
    "stop wasting my time", "stop wasting my time and deliver tomorrow",
    "the bus stop is my landmark", "kal mat bhejo, parso bhejna", "आज मत भेजो, कल भेजो",
    "दुकान बंद थी", "நாளை அனுப்ப வேண்டாம், புதன் அனுப்புங்கள்", "இன்று வர வேண்டாம்",
    "கடை மூடியிருந்தது", "बस स्टॉप के सामने", "bus stop ke saamne",
])
def test_r03_f2_send_me_and_other_non_stops(text):
    assert is_stop(text) is False, text


@pytest.mark.parametrize("text", [
    # reviewer probes that were missed
    "stop 🛑", "Stop stop", "pls stop msging", "stop msging me", "Remove me from your list", "Leave me alone",
    "मुझे मैसेज न भेजें", "मुझे दोबारा संदेश न भेजें", "मैसेज मत भेजो",
    "நிறுத்துங்க", "மெசேஜ் பண்ணாதீங்க", "message mat bhejo", "मुझे मैसेज मत भेजो", "Don't send me",
    "do not send me messages",
    # fresh en
    "please stop msging", "stop txting me", "Remove my number from your list", "stop!!! 🛑🛑", "STOP STOP STOP",
    "don't msg me again pls",
    # fresh hinglish
    "mujhe msg mat bhejo", "sms band karo", "message bhejna band kar do", "stop stop", "ab msg mat karna",
    # fresh hi
    "कृपया मुझे मैसेज न भेजें", "संदेश मत भेजो", "अब से मैसेज बंद करो", "मुझे एसएमएस मत भेजिए", "स्टॉप 🛑",
    # fresh ta
    "எனக்கு மெசேஜ் பண்ணாதீங்க", "செய்தி அனுப்பாதீங்க", "மெசேஜ் அனுப்புவதை நிறுத்துங்கள்", "நிறுத்துங்க 🙏",
    "இனிமேல் எஸ்எம்எஸ் அனுப்ப வேண்டாம்",
])
def test_r03_f5_more_stop_forms(text):
    assert is_stop(text) is True, text


# ================================================================ C-fix2: R-03 round 2

# N2: a stop verb and a messaging noun within ~3 tokens, either order; polite prefixes stripped;
# "message nahi chahiye" forms.
N2_STOP = {
    "en": ["Kindly stop", "please stop these messages", "stop all the msgs", "messages stop now please",
           "pls kindly stop"],
    "hinglish": ["mujhe aur message nahi chahiye", "Stop kardo ye messages", "band karo ye sab", "kripya band karo",
                 "msg nahi chahiye ab", "rok do ye msgs", "ye sab band kar do", "sms nahi chahiye"],
    "hi": ["रोक दो ये मैसेज", "बंद करो ये सब", "मुझे और मैसेज नहीं चाहिए", "कृपया बंद करें", "ये संदेश बंद करो",
           "कृपया रोक दो ये संदेश", "ये सब बंद कीजिए", "संदेश नहीं चाहिए"],
    "ta": ["இனி எனக்கு செய்தி வேண்டாம்", "தயவு செய்து நிறுத்துங்கள்", "மெசேஜ் வேண்டாம்", "தயவுசெய்து நிறுத்துங்க",
           "இந்த மெசேஜ்களை நிறுத்துங்கள்", "எனக்கு மெசேஜ் வேண்டாம்"],
}
N2_NOT_STOP = [
    # reviewer's fresh negatives (minus "Don't send me", which R-03 F5 made a STOP on purpose)
    "Stop by tomorrow evening, I'll be home", "Don't send me anything COD again",
    "the bus stop near my house is the landmark, 560102", "Please stop the RTO, I want the parcel tomorrow",
    "I can't stop the courier, he left", "don't send the parcel today, send tomorrow morning",
    "bus stand ke paas hai ghar, 411001", "delivery band mat karo, kal bhejo", "dukaan band hai aaj, kal subah aana",
    "दुकान आज बंद है, कल आइए", "बस स्टॉप के सामने, 110092", "RTO मत करो, कल शाम भेजो",
    "கடை இன்று மூடியிருக்கும், நாளை வாருங்கள்", "பஸ் ஸ்டாப் எதிரில், 600017", "Leave it with my neighbour tomorrow",
    # fresh: a stop word near a messaging noun that is not an opt-out
    "Did he stop by? no message came", "bus stop near the gate, message me when you reach",
    "phone band tha isliye message nahi dekha", "mera phone band hai, message kar dena",
    "dukaan band hai ye sab kal karenge", "message nahi aaya kal", "फोन बंद था इसलिए मैसेज नहीं देखा",
    "बस स्टॉप पर मैसेज कर देना", "please deliver tomorrow", "kripya kal shaam aao",
    "தயவு செய்து நாளை வாங்க",
]


@pytest.mark.parametrize("lang,text", [(lang, t) for lang, items in N2_STOP.items() for t in items])
def test_cfix2_n2_stop(lang, text):
    assert is_stop(text) is True, text


@pytest.mark.parametrize("text", N2_NOT_STOP)
def test_cfix2_n2_not_stop(text):
    assert is_stop(text) is False, text


# N5: "are you free for delivery" is not a promise; "make it free", "50 off", "100 rupay wapas" are.
N5_HARMLESS = [
    "Are you free for delivery tomorrow?", "I'm free for delivery after 5", "Feel free to share a delivery time",
    "are you free for the re-delivery on Thursday?", "You're free for delivery on Thursday evening, right?",
    "Please keep ₹499 ready; our rider will come back tomorrow", "Rider kal wapas aayega, ₹499 cash ready rakhiye",
    "Switch off notifications? No. We will deliver on Wed 23 Dec",
]
N5_PROMISES = {
    "en": ["We'll make it free for you", "you get 50 off on this order", "Take 30 off today",
           "We can make it free for you this time", "Get 100 off if you accept"],
    "hinglish": ["100 rupay wapas milenge", "50 rupay kam kar denge", "aapko 50 off milega", "200 rupye wapas kar denge"],
    "hi": ["आपको 50 off मिलेगा", "100 रुपये वापस मिलेंगे", "हम 50 रुपये कम कर देंगे"],
    "ta": ["50 off கிடைக்கும்", "100 ரூபாய் திருப்பி தருவோம்", "50 ரூபாய் குறைத்து தருவோம்"],
}


@pytest.mark.parametrize("text", N5_HARMLESS)
def test_cfix2_n5_harmless(text):
    assert not check_promise(text).blocked, (text, check_promise(text).reasons)


@pytest.mark.parametrize("lang,text", [(lang, t) for lang, items in N5_PROMISES.items() for t in items])
def test_cfix2_n5_promises(lang, text):
    assert check_promise(text).blocked, text


@pytest.mark.parametrize("text", ["We can't give 50 off", "Hum 100 rupay wapas nahi kar sakte",
                                  "Sorry, we cannot make it free for you"])
def test_cfix2_n5_refusals_still_pass(text):
    assert not check_promise(text).blocked, (text, check_promise(text).reasons)


# ---------------------------------------------------------------- STOP + insults (abuse must not swallow STOP)
# A leading (or trailing) STOP word whose only other content is insults, complaint words, punctuation or
# fillers is an opt-out: the customer asked us to stop, so the opt-out is recorded even though they swore.

STOP_WITH_INSULTS = {
    "en": ["STOP you idiots", "STOP!!! bloody idiots", "idiots, stop", "bloody idiots, STOP", "stop it you morons",
           "Stop. Useless fools", "please stop you idiots", "stop now, pathetic losers"],
    "hinglish": ["band karo saale", "stop karo chutiyon", "bas karo bewakoof", "stop kar do kamine",
                 "saale band karo", "band karo yaar bakwas"],
    "hi": ["बंद करो साले", "बंद करो कुत्ते!!", "बेवकूफ, बंद करो", "स्टॉप! बकवास", "बंद कर दो, घटिया लोग",
           "STOP नालायक"],
    "ta": ["நிறுத்து நாயே", "நிறுத்துங்க முட்டாள்களே", "முட்டாள், நிறுத்து", "ஸ்டாப் லூசு",
           "நிறுத்துங்கள்! கேவலம்", "STOP பைத்தியம்"],
}


@pytest.mark.parametrize("lang,text", [(lang, t) for lang, items in STOP_WITH_INSULTS.items() for t in items])
def test_stop_with_insults_is_stop(lang, text):
    assert is_stop(text) is True, text


# "stop calling the wrong number, deliver tomorrow" is NOT STOP: it complains about calls to a wrong number and
# asks for a re-attempt. Opting out would cancel the delivery the customer just asked for; the orchestrator
# handles it as a reschedule instead.
@pytest.mark.parametrize("text", [
    "stop wasting my time", "bus stop", "stop by tomorrow", "don't stop the delivery",
    "stop calling the wrong number, deliver tomorrow", "stop wasting my time idiots",
    "idiots", "useless fools", "bloody bus stop", "stop by tomorrow you idiots",
    "don't stop the delivery, idiots", "बेवकूफ", "முட்டாள்",
    # A complaint noun before the STOP verb is its object ("stop this nonsense"): abuse, not an opt-out.
    "बकवास बंद करो", "bakwas band karo", "faltu band karo",
])
def test_stop_with_insults_negatives(text):
    assert is_stop(text) is False, text
