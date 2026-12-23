"""R-08 B1: a STOP with other words around it is still an opt-out. R-08 M6: numbers written in words."""
from __future__ import annotations

import pytest

from app.safety.guard import check_promise, is_stop
from app.safety.pii import is_llm_safe, mask_log_text, mask_pii

STOP = [
    "STOP! I said STOP", "I said STOP", "STOP, I'm done with you people", "STOP. Cancel my order", "STOP cancel it",
    "STOP I don't want this order", "STOP bhai, bahut ho gaya", "STOP yaar", "STOP!! enough", "Stop. Not interested.",
    "STOP. deliver nothing", "STOP\nkal shaam ko bhej do", "stop, dont call me in the evening", "stop. no more, please",
    "remove my number from ur list", "can u pls stop", "bhai stop kar", "unsub", "opt me out of this", "stop sending the damn messages",
    "msg mat kro ab", "msg band kro yaar", "message band kro", "mujhe pareshan mat karo ye msg bhej bhej ke",
    "message anuppadhinga", "msg pannadheenga", "podhum niruthunga",
    "स्टॉप करो ये सब", "परेशान मत करो मुझे बार बार मैसेज करके", "बंद कर दीजिए प्लीज़", "ஸ்டாப் பண்ணுங்க இதெல்லாம்",
    "enough, stop", "ok stop now", "tomorrow evening. STOP", "tomorrow evening STOP", "yes, stop",
    "stop sending", "stopp", "s t o p", "STOP this", "STOP 🙏 please bhaiya", "Take me off your list", "Opt me out",
    "remove me from this", "DND", "Do not disturb me",
    "band karo bhai", "bas band karo yaar", "mat karo message", "STOP pannunga", "message panna vendam",
    "STOP करो", "STOP कीजिए", "भाई STOP", "बंद करो भाई", "बस बंद करो", "बहुत हो गया, बंद करो",
    "STOP ஐயா", "போதும் நிறுத்து", "நிறுத்துங்க, போதும்",
]
# R-08 round 3 B1: a day, "wrong", "address" or "send" after the STOP is not a request by itself.
STOP += [
    "Stop, wrong number", "stop. wrong number", "Stop, wrong person", "STOP wrong number", "stop. galat number hai", "Stop. Not my address",
    "STOP I dont live at this address", "STOP you send too many messages", "Stop. you people send messages all day",
    "stop. every morning same message", "STOP every day you send this", "Stop. I already told you today", "stop. never come here",
    "ஸ்டாப். காலையில் தொந்தரவு", "opt me out of delivery messages", "Stop, I will come and collect it",
    "Please stop. I will order again on Monday", "stop sending my number to others", "stop bhejna", "band karo, kal se mat bhejna",
    "बंद करो, रोज सुबह मैसेज आता है", "stop, roz subah message", "stop, address galat hai",
]
NOT_STOP = [
    "pareshan mat ho kal shaam bhej dena, aane se pehle message kar dena", "message kar do aane se pehle, pareshan na ho",
    "परेशान मत हो, आने से पहले मैसेज कर देना", "stop, kal shaam ko bhejna, aane se pehle message kar dena", "stop sending my parcel to the old address",
    "stop, tomorrow morning", "stop. kal mat aana, parso aana", "wait stop, please deliver on saturday",
    # R-08 round 2 B1: "stop" as "hold on", with the correction after it.
    "Wait, stop. I want it on friday evening not thursday", "Stop! not morning, evening", "stop, dont return it. bring it tomorrow evening",
    "stop, wrong address. it is Flat 12, Rose Villa, Baner Road, Pune 411045", "stop. come friday", "stop, send it to my office",
    "stop\nkal shaam ko bhej do", "ruko, stop. parso subah", "रुको, stop। शुक्रवार को भेजो", "stop, நாளை மாலை வாங்க",
    "ask the driver to STOP", "STOP ke paas ghar hai", "deliver near petrol pump STOP", "my address is near Pit STOP",
    "opt me out of COD", "remove me from this address", "stop sending the same boy, send another one tomorrow morning",
    "stop sending it to my old address, new one is Flat 4 Rose Apts", "परेशान मत करो", "pareshan mat karo", "message kar do ab",
    "don't stop at the gate", "bus stop ke paas", "near bus stop", "near the bus STOP", "the courier did not stop",
    "stop at gate 2", "flat 4, Stop N Shop", "flat 4, Shanti Apts, bus stop, 400013", "metro stop, gate 2",
    "Stop the return, deliver tomorrow", "STOP the return, deliver tomorrow", "stop the return", "RTO band karo, deliver karo",
    "return mat karo", "gate band hai", "gate band rahega", "shop closed, stop by tomorrow", "dukaan band hai kal",
    "don't stop, deliver tomorrow", "Stop calling me, just deliver tomorrow morning", "non-stop rain here, come tomorrow",
    "पास में बस स्टॉप है", "बस स्टॉप, गली 4", "गेट बंद है, कल आना", "दुकान, बंद", "bas stop ke paas",
    "enough time tomorrow", "tomorrow is ok bhai", "போதும் நாளைக்கு வாங்க",
]

# Written after the rules, to check them on wording they were not built from.
STOP += [
    'stop. i didnt order anything',
    'Stop! leave me alone',
    'stop pls im at work',
    'stop, not interested in this',
    'STOP. this is not mine',
    'stop. who gave you my number',
    'Stop. I am sick of this',
    'ok stop, bye',
    'stop, i will complain to police',
    'stop. dont come to my house',
    'Stop, I already bought it from the shop today',
    'stop. enough of your messages every evening',
    'STOP IT',
    'stop texting',
    'please stop, this is harassment',
    'stop karo, main ye number use nahi karta',
    'band karo, mujhe nahi chahiye',
    'stop bhai galat number',
    'bas band karo roz roz',
    'stop, kitni baar bologe',
    'stop, mat bhejo kuch bhi',
    'band karo ye sab kal se',
    'बंद करो, गलत नंबर है',
    'स्टॉप, मुझे नहीं चाहिए',
    'बंद करो, रोज शाम को परेशान करते हो',
    'नहीं चाहिए, बंद करो',
    'बंद करो। मेरा नंबर हटा दो',
    'நிறுத்துங்க, தப்பான நம்பர்',
    'ஸ்டாப், தினமும் காலை மெசேஜ்',
    'நிறுத்து, வேண்டாம்',
    'stop, wrong number da',
    'போதும், நிறுத்துங்க. இது என் நம்பர் இல்ல',
    'Pls stop i am in a meeting',
]
NOT_STOP += [
    'stop stop, i said friday',
    'wait stop, not today, tomorrow',
    'hold on, stop. bring it saturday morning',
    'stop, i mean evening',
    'oh stop, deliver on friday instead',
    'stop, dont cancel it',
    'Stop. Please deliver it tomorrow',
    'ruko stop, kal nahi parso',
    'stop stop, shaam ko bhejo',
    'are stop, subah nahi dopahar ko',
    'stop, return mat karo, kal bhej do',
    'रुको, स्टॉप, कल नहीं परसों',
    'स्टॉप, शाम को भेजो',
    'ஸ்டாப், நாளைக்கு இல்ல வெள்ளி',
    'நிறுத்துங்க, நாளை மாலை வாங்க',
    'the lift will stop at 3rd floor',
    'my stop is Andheri',
    'auto stop ke saamne',
    'bus band hai kal',
    'courier stop at main gate',
    'dukaan band karke aaunga shaam ko',
    'gate band kar do jab aao',
    'tension mat lo, message kar dena',
    "don't stop the delivery",
    'please dont stop my order',
    'stop by at 6 pm',
    'will you stop at my office',
    'stop im coming down',
    'stop i am at home tomorrow evening',
]


@pytest.mark.parametrize("text", STOP)
def test_stop_with_other_words_is_an_opt_out(text):
    assert is_stop(text) is True


@pytest.mark.parametrize("text", NOT_STOP)
def test_the_word_stop_about_something_else_is_not(text):
    assert is_stop(text) is False


NUMBERS = [
    "call nine eight seven six five four three two one zero", "my number is nine eight 76543210",
    "nine-eight-seven-six, five four three two one zero", "double nine eight seven six five four three two one",
    "nau aath saat chhe paanch chaar teen do ek shunya pe call karo", "नौ आठ सात छह पाँच चार तीन दो एक शून्य पर बात करो",
    "ninety eight seventy six fifty four thirty two ten", "अट्ठानवे छिहत्तर चौवन बत्तीस दस", "onbadhu ettu ezhu aaru anju naalu moonu rendu onnu",
    "ஒன்பது எட்டு ஏழு ஆறு ஐந்து நான்கு மூன்று இரண்டு ஒன்று பூஜ்யம்", "pin is four zero zero zero one three",
]


@pytest.mark.parametrize("text", NUMBERS)
def test_numbers_in_words_are_masked_and_kept_from_the_llm(text):
    masked = mask_pii(text)
    assert masked.tokens and masked.restore(masked.text) == text
    assert not is_llm_safe(text)
    assert not any(w in masked.text.casefold() for w in ("eight", "aath", "आठ", "எட்டு", "zero"))


def test_masked_phone_in_words_reads_like_any_other_masked_phone():
    masked = mask_pii("call nine eight seven six five four three two one zero").text
    assert masked == "call [PHONE_1]" and is_llm_safe(masked)
    assert "eight" not in mask_log_text("bad input: nine eight seven six five four three two one zero")


@pytest.mark.parametrize("text", [
    "one or two days", "ek do din mein bhej do", "do teen din baad", "come at two or three", "एक दो दिन बाद", "do one thing",
    "between four and six tomorrow", "25 26 27 ko", "twenty six december", "दस ग्यारह बजे", "naalu mani", "இரண்டு மூன்று நாள்"])
def test_everyday_numbers_are_left_alone(text):
    assert mask_pii(text).text == text


@pytest.mark.parametrize("text", ["Pay only 300 instead of 399", "We'll send back the 399", "Special price for you", "We will give back Rs 399"])
def test_price_promises_without_the_usual_words(text):
    assert check_promise(text).blocked


@pytest.mark.parametrize("text", ["We will send it back to Wakefit", "Come at 6 instead of 5", "Please pay 399 to the courier"])
def test_price_rules_leave_normal_sentences(text):
    assert not check_promise(text).blocked
