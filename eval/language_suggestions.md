# Hindi and Tamil fixes (all 12 approved by the user and applied, Wed 23 Dec)

Every Hindi and Tamil reply in `eval/template_review.md` and every phrase in the web app was read against its English meaning. Nothing promises money, no reply has the wrong meaning, and the polite forms are consistent. These are the lines worth changing. The first pass was not done by a native speaker, so the Tamil rows need a back-translation check.

`template_review.md` shows the wording after these changes.

## Clear mistakes
| # | Where | Now | Suggested | Why |
|---|---|---|---|---|
| 1 | Hindi `handoff` | हम यह बात **हमारी** डिलीवरी टीम को भेज रहे हैं। | हम यह बात **अपनी** डिलीवरी टीम को भेज रहे हैं। | Hindi needs अपनी after हम |
| 2 | Hindi `reminder` | Dellivery से याद दिलाना: | Dellivery की ओर से रिमाइंडर: | "याद दिलाना" reads like an unfinished instruction |
| 3 | Hindi `ask_slot_day` | {slot_label} **में** किस दिन डिलीवर करें? | {slot_label} **के समय** किस दिन डिलीवर करें? | "सुबह में" is not natural |
| 4 | Tamil `visit_time_info` | உங்கள் டெலிவரி {when} **அன்று** பதிவு செய்யப்பட்டுள்ளது. | உங்கள் டெலிவரி பதிவு செய்யப்பட்டுள்ளது: {when}. | அன்று means "on that day" but lands after "evening" |
| 5 | Tamil `pincode_invalid` | {pincode} சரியான பின்கோடு **இல்லை**. | {pincode} சரியான பின்கோடு **அல்ல**. | "is not" needs அல்ல |
| 6 | Tamil `success_prepaid`, `success_prepaid_mode` | உங்கள் ஆர்டர் இப்போது ஆன்லைன் பேமெண்ட் | உங்கள் ஆர்டர் இப்போது ஆன்லைன் பேமெண்டுக்கு மாற்றப்பட்டுள்ளது | The sentence has no verb ("your order is now online payment") |
| 7 | Tamil chat label "Sending" | அனுப்புகிறது | அனுப்பப்படுகிறது | "it sends" should be "being sent" |
| 8 | Tamil mic button "Stop listening" | கேட்பதை நிறுத்து | கேட்பதை நிறுத்துங்கள் | Blunt form; the start button is polite |

## Smoother wording, optional
| # | Where | Now | Suggested | Why |
|---|---|---|---|---|
| 9 | Hindi `visit_time_info`, second sentence | हम उस समय के भीतर सटीक समय नहीं बता सकते, और यह भी नहीं कि डिलीवरी पार्टनर आने से पहले कॉल करेंगे या नहीं। | हम यह नहीं बता सकते कि डिलीवरी ठीक कितने बजे होगी, या डिलीवरी पार्टनर आने से पहले कॉल करेंगे या नहीं। | "समय" twice, stiff |
| 10 | Hindi greetings, first words | नमस्ते, Dellivery से। | नमस्ते, यह Dellivery है। | A full sentence, same as the "who is this?" replies |
| 11 | Tamil `confirm_alt_sunday`, `confirm_alt_too_far` | அருகிலுள்ள நேரம்: | கிடைக்கக்கூடிய நேரம்: | அருகிலுள்ள is "near" as in a place; the new one is "available time" |
| 12 | Tamil `thanks` | நல்ல நாளாக அமையட்டும். | இந்த நாள் இனிய நாளாக அமையட்டும். | The usual phrase |
