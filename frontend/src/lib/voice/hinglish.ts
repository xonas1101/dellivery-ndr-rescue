/**
 * Hinglish replies for a Hindi voice. No voice reads Roman Hindi well: an English one says "aapka"
 * as an English word, and so does a Hindi one. The agent's replies are fixed templates, so every
 * word they use is listed here in Devanagari. Only the voice gets this text, never the screen.
 * `hinglish.test.ts` fails when a template uses a word that is missing.
 */
const WORDS: Record<string, string> = Object.fromEntries(
  `
aa आ|aane आने|aap आप|aapka आपका|aapke आपके|aapki आपकी|aapko आपको|aapne आपने|aapse आपसे|aaya आया|aayega आएगा
ab अब|abhi अभी|accha अच्छा|agla अगला|agle अगले|andar अंदर|apna अपना|aur और
baad बाद|baar बार|baare बारे|baat बात|badal बदल|badalne बदलने|badla बदला|band बंद|bata बता|bataya बताया|bataye बताए|batayegi बताएगी|batayein बताएँ
beech बीच|bhej भेज|bheja भेजा|bhejega भेजेगा|bhejenge भेजेंगे|bheji भेजी|bhejiye भेजिए|bhejna भेजना|bhejne भेजने|bhi भी
chahenge चाहेंगे|chahte चाहते|chhupa छुपा|chuka चुका|chun चुन|chune चुने|chuniye चुनिए
de दे|dein दें|denge देंगे|deta देता|di दी|dhanyavaad धन्यवाद|din दिन|diya दिया|dobara दोबारा|dopahar दोपहर|ek एक
gaya गया|gayi गई|ghar घर|haan हाँ|hai है|hain हैं|hamara हमारा|hamare हमारे|hamari हमारी|hi ही|ho हो|hoga होगा|hoti होती|hua हुआ|hui हुई|hum हम|humse हमसे
inmein इनमें|is इस|ise इसे|isliye इसलिए|ja जा|jawab जवाब|jayega जाएगा|jo जो
ka का|kab कब|kabhi कभी|kaha कहा|kahein कहें|kar कर|karega करेगा|karegi करेगी|karein करें|karenge करेंगे|karke करके|karne करने|kaunsa कौन सा|ke के|ki की
kis किस|kisi किसी|ko को|koi कोई|kuch कुछ|kya क्या|lekin लेकिन|lijiye लीजिए|likhein लिखें|liya लिया|liye लिए
madad मदद|mangwane मँगवाने|mein में|naam नाम|nahi नहीं|namaste नमस्ते|nayi नई|nazdeek नज़दीक|ne ने|nikal निकल
paas पास|paaye पाए|pahunchi पहुँची|par पर|pareshani परेशानी|paya पाया|payi पाई|pehle पहले|phir फिर|pooch पूछ|pura पूरा
raha रहा|rahe रहे|rahega रहेगा|rakhein रखें|saath साथ|sabse सबसे|sahi सही|saka सका|sakate सकते|sakte सकते|saki सकी|samajh समझ|sampark संपर्क|se से|shaam शाम|shehar शहर|sirf सिर्फ़|subah सुबह
tak तक|tay तय|tha था|theek ठीक|unse उनसे|us उस|usi उसी|wajah वजह|wapas वापस|woh वह|ya या|yahan यहाँ|yahin यहीं|yeh यह|zyada ज़्यादा
somvaar सोमवार|mangalvaar मंगलवार|budhvaar बुधवार|guruvaar गुरुवार|shukravaar शुक्रवार|shanivaar शनिवार|ravivaar रविवार|sunday संडे
january जनवरी|february फ़रवरी|march मार्च|april अप्रैल|may मई|june जून|july जुलाई|august अगस्त|september सितंबर|october अक्टूबर|november नवंबर|december दिसंबर
address एड्रेस|book बुक|booking बुकिंग|call कॉल|cash कैश|change चेंज|chat चैट|check चेक|confirm कन्फ़र्म|deliver डिलीवर|delivery डिलीवरी|dellivery डिलीवरी|detail डिटेल|details डिटेल्स|digit डिजिट|discount डिस्काउंट
email ईमेल|exact एग्ज़ैक्ट|flat फ़्लैट|house हाउस|landmark लैंडमार्क|link लिंक|member मेंबर|message मैसेज|messages मैसेज|number नंबर|official ऑफ़िशियल|on ऑन|online ऑनलाइन|option ऑप्शन|order ऑर्डर
partner पार्टनर|pay पे|payment पेमेंट|phone फ़ोन|pincode पिनकोड|please प्लीज़|problem प्रॉब्लम|ready रेडी|refund रिफ़ंड|reminder रिमाइंडर|reply रिप्लाई|request रिक्वेस्ट
save सेव|seller सेलर|slot स्लॉट|sorry सॉरी|stop स्टॉप|street स्ट्रीट|support सपोर्ट|system सिस्टम|team टीम|time टाइम|try ट्राई|update अपडेट|wait वेट
`
    .trim()
    .split(/[|\n]/)
    .map((pair) => {
      const cut = pair.indexOf(" ");
      return [pair.slice(0, cut), pair.slice(cut + 1)];
    }),
);

const ENGLISH_DAYS: Record<string, string> = {
  somvaar: "Monday", mangalvaar: "Tuesday", budhvaar: "Wednesday", guruvaar: "Thursday", shukravaar: "Friday", shanivaar: "Saturday", ravivaar: "Sunday",
};

/** With no Hindi voice, an English one reads the reply. It misreads "Budhvaar", so it says "Wednesday". */
export function hinglishForEnglishVoice(text: string): string {
  return text.replace(/\b(?:somvaar|mangalvaar|budhvaar|guruvaar|shukravaar|shanivaar|ravivaar)\b/gi, (d) => ENGLISH_DAYS[d.toLowerCase()]!);
}

/** Words with no entry (brand names, places, what the customer typed) stay as they are. */
export function hinglishForHindiVoice(text: string): string {
  return text.replace(/[A-Za-z]+/g, (w) => (Object.hasOwn(WORDS, w.toLowerCase()) ? WORDS[w.toLowerCase()]! : w));
}
