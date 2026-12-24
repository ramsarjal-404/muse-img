"""Seed taxonomy and attribute vocabularies.

This is a starting point, not a limit: ``library/categories.py`` keeps the live
tree in the database, where the agent adds categories it discovers and the user
renames, merges or removes them.
"""

from __future__ import annotations

# name: (prompts, terms that count as evidence in titles/tags, children)
Node = tuple[list[str], list[str], dict]


def _n(prompts: str | list[str], terms: str = "", children: dict | None = None) -> Node:
    return ([prompts] if isinstance(prompts, str) else prompts, [t.strip() for t in terms.split(",") if t.strip()], children or {})


SEED: dict[str, Node] = {
    "Illustrations": _n(["an illustration", "a drawing", "an illustrated artwork"],
                        "illustration, drawing, illustrated, cartoon, sketch, engraving, lithograph", {
        "Editorial": _n(["an editorial illustration from a magazine", "a conceptual editorial illustration", "a satirical magazine cartoon"],
                        "editorial, magazine illustration, satire, political cartoon, caricature, magazine cover"),
        "Flat": _n(["a flat design illustration with solid colors", "a flat vector illustration of people"], "flat design, flat illustration"),
        "Minimal": _n(["a minimalist illustration with lots of empty space"], "minimal, minimalist"),
        "Geometric": _n(["a geometric illustration made of simple shapes"], "geometric, cubist, cubism"),
        "Hand-Drawn": _n(["a hand-drawn pencil sketch", "a loose ink drawing", "a pen and ink drawing"], "hand drawn, sketch, pencil, ink drawing, charcoal"),
        "Watercolour": _n(["a watercolor painting", "a watercolor illustration"], "watercolor, watercolour, aquarelle, gouache"),
        "Vector": _n(["clean vector clip art", "a digital vector graphic illustration"], "vector, svg, clip art, clipart"),
        "Japanese": _n(["a japanese woodblock print", "a japanese ukiyo-e illustration", "a japanese anime illustration"],
                       "japanese, ukiyo-e, ukiyoe, manga, anime, hokusai, hiroshige, edo"),
        "Indian": _n(["an indian miniature painting", "a mughal painting", "traditional indian folk art"],
                     "indian miniature, mughal, rajput, madhubani, warli, pahari, kalighat, ravi varma"),
        "Vintage": _n(["a vintage engraving illustration from an old book", "a victorian book illustration", "a retro 1950s illustration"],
                      "vintage, victorian, engraving, antique, 19th century, etching"),
        "Surrealism": _n(["a surrealist dreamlike illustration"], "surreal, surrealism, dreamlike"),
        "Comic": _n(["a comic book page with panels", "a comic strip"], "comic, comics, comic strip, graphic novel"),
        "Character-Design": _n(["a character design sheet", "an illustrated cartoon character on a plain background"], "character design, mascot, character sheet"),
        "3D": _n(["a 3d rendered cartoon illustration"], "3d illustration"),
    }),
    "Photography": _n(["a photograph", "a photo taken with a camera", "a photo of a person", "a photo of a place outdoors"], "photograph, photo, photography, dslr", {
        "Portrait": _n(["a portrait photograph of a person", "a close-up photo of a face"], "portrait, headshot"),
        "Fashion": _n(["a fashion photograph of a model wearing designer clothes"], "fashion, model, haute couture"),
        "Cinematic": _n(["a cinematic film still with dramatic lighting", "a moody cinematic photograph"], "cinematic, film still, moody"),
        "Street": _n(["a candid street photograph of people in a city"], "street photography, street"),
        "Architecture": _n(["an architectural photograph of a building", "a photo of modern architecture"], "architecture, building, facade, skyscraper"),
        "Product": _n(["a studio product photograph on a clean background"], "product photography, packshot"),
        "Lifestyle": _n(["a lifestyle photograph of people at home"], "lifestyle"),
        "Landscape": _n(["a landscape photograph of nature", "a photo of mountains and sky"], "landscape, mountain, seascape, nature"),
        "Black-and-White": _n(["a black and white photograph"], "black and white, monochrome, blackandwhite"),
        "Editorial": _n(["an editorial photograph for a magazine story", "a photojournalism picture of an event"], "photojournalism, documentary, editorial photography"),
    }),
    "Graphic-Design": _n(["a graphic design poster with text", "a printed graphic design layout with typography"],
                         "poster, graphic design, advertisement, packaging, typography, branding, layout", {
        "Posters": _n(["a poster with bold graphics and lettering", "a vintage travel poster", "an event poster"], "poster, affiche, placard"),
        "Typography": _n(["a typographic composition made of letters", "a type specimen"], "typography, lettering, type specimen, typeface, calligraphy, font"),
        "Packaging": _n(["product packaging design", "a printed product label or box"], "packaging, label, matchbox, box art, crate label"),
        "Branding": _n(["a brand identity design with logo and stationery"], "branding, brand identity, logo, letterhead"),
        "Swiss-Design": _n(["a swiss international style poster with grid and sans-serif type"], "swiss design, international typographic style, helvetica"),
        "Retro": _n(["a retro advertisement from the 1960s", "a vintage printed advertisement"], "retro, vintage, advertisement, trade card"),
        "Experimental": _n(["an experimental avant-garde graphic design collage"], "experimental, avant-garde, constructivism, dada"),
    }),
    "UI-UX": _n(["a user interface design screenshot", "a screenshot of a software application", "a website design mockup"],
                "user interface, ui design, ux, screenshot, web design, app design, dashboard, wireframe", {
        "Dashboards": _n(["an analytics dashboard interface with charts"], "dashboard, analytics, admin panel"),
        "Mobile-Apps": _n(["a mobile app user interface on a phone screen"], "mobile app, ios, android, app design"),
        "Websites": _n(["a website page design"], "website, web design, webpage"),
        "Landing-Pages": _n(["a landing page design with a hero section and call to action button"], "landing page"),
        "SaaS": _n(["a software as a service web application interface"], "saas, web app, software"),
        "Design-Systems": _n(["a ui kit showing buttons, inputs and components"], "design system, ui kit, style guide, wireframe"),
    }),
    "Digital-Art": _n(["a digital painting", "abstract digital art", "generative computer art"], "digital art, digital painting, generative, fractal, glitch"),
    "Concept-Art": _n(["concept art of a fantasy environment", "science fiction concept art"], "concept art, matte painting, environment design, sci-fi"),
    "Motion-Design": _n(["a motion graphics storyboard with frames"], "motion graphics, motion design, storyboard, animated gif, animation frames"),
    "Textures": _n(["a close-up of a surface texture", "a seamless material texture of stone, paper or fabric"], "texture, surface, grunge, material"),
    "Patterns": _n(["a seamless repeating pattern", "a decorative wallpaper or textile pattern"], "pattern, wallpaper, textile, tile, ornament, seamless"),
    "Icons": _n(["a set of simple icons", "a single pictogram icon"], "icon, icons, pictogram, glyph, symbol"),
    "3D-Rendering": _n(["a 3d render", "a computer generated 3d scene with realistic materials"], "3d render, blender, cgi, 3d model, raytracing, octane"),
}

# Styles that may become folders once enough images share them. The agent also
# considers frequent source tags, so discovery is not restricted to this list.
EMERGENT: dict[str, dict[str, str]] = {
    "Illustrations": {
        "Art-Nouveau": "an art nouveau illustration with flowing ornamental lines", "Art-Deco": "an art deco illustration",
        "Botanical": "a botanical illustration of a plant", "Woodcut": "a woodcut or linocut print", "Childrens-Book": "a children's book illustration",
        "Fantasy": "a fantasy illustration with mythical creatures", "Scientific": "a scientific anatomical illustration",
        "Pixel-Art": "pixel art", "Isometric": "an isometric illustration", "Line-Art": "minimal black line art", "Pop-Art": "a pop art illustration",
        "Chinese": "a traditional chinese ink painting", "Persian": "a persian miniature painting", "African": "an african art illustration",
        "Medieval": "a medieval illuminated manuscript illustration", "Collage": "a paper collage artwork", "Fashion": "a fashion illustration of a dress",
        "Zoological": "a natural history illustration of an animal", "Maps": "an illustrated map", "Magazine-Covers": "a magazine cover with a title at the top",
        "Portraits": "an illustrated portrait of a person", "Landscapes": "an illustrated landscape", "Architecture": "an illustration of a building"},
    "Photography": {
        "Wildlife": "a wildlife photograph of an animal", "Food": "a food photograph", "Macro": "a macro close-up photograph", "Aerial": "an aerial drone photograph",
        "Night": "a night photograph with city lights", "Still-Life": "a still life photograph", "Sports": "a sports action photograph",
        "Abstract": "an abstract photograph", "Travel": "a travel photograph", "Interiors": "a photograph of an interior room", "Automotive": "a photograph of a car",
        "Vintage-Photography": "an old sepia photograph from the 1800s", "Underwater": "an underwater photograph"},
    "Graphic-Design": {
        "Book-Covers": "a book cover design", "Magazine-Covers": "a magazine cover design", "Album-Covers": "a music album cover", "Art-Deco": "an art deco poster",
        "Bauhaus": "a bauhaus poster with geometric shapes", "Psychedelic": "a psychedelic 1960s concert poster", "Propaganda": "a wartime propaganda poster",
        "Infographics": "an infographic with data and icons", "Stamps": "a postage stamp", "Travel-Posters": "a vintage travel poster",
        "Film-Posters": "a movie poster", "Art-Nouveau": "an art nouveau advertising poster"},
    "UI-UX": {"Ecommerce": "an online store product page interface", "Fintech": "a banking or finance app interface", "Smartwatch": "a smartwatch interface",
              "Games": "a video game user interface"},
}

# Things a search returns that are not visual references.
JUNK = ["a scanned page of printed text", "a page of a book filled with text", "a typed document", "a blank page", "a map with place names",
        "a table of numbers", "a library stamp on an empty book page", "a book binding or closed book cover without artwork",
        "a photo of a sign", "a museum object photographed on a grey background", "handwritten letter"]

ATTRIBUTES: dict[str, dict[str, str]] = {
    "style": {
        "Minimal": "a minimalist artwork", "Geometric": "a geometric artwork with simple shapes", "Contemporary": "a contemporary modern artwork",
        "Vintage": "a vintage artwork from the early 20th century", "Retro": "a retro mid-century artwork", "Art Nouveau": "an art nouveau artwork",
        "Art Deco": "an art deco artwork", "Surreal": "a surreal artwork", "Abstract": "an abstract artwork", "Realistic": "a realistic detailed artwork",
        "Impressionist": "an impressionist painting", "Expressionist": "an expressionist artwork", "Pop Art": "a pop art artwork",
        "Flat": "a flat design artwork with solid colors", "Cartoon": "a cartoon style artwork", "Classical": "a classical academic painting",
        "Psychedelic": "a psychedelic artwork", "Folk": "a folk art artwork", "Ornamental": "an ornate decorative artwork", "Gothic": "a dark gothic artwork",
        "Futuristic": "a futuristic artwork", "Naive": "a childlike naive artwork", "Victorian": "a victorian era illustration", "Editorial": "an editorial magazine artwork"},
    "technique": {
        "Engraving": "an engraving or etching with fine lines", "Watercolour": "a watercolor painting", "Oil painting": "an oil painting", "Pencil drawing": "a pencil drawing",
        "Pen and ink": "a pen and ink drawing", "Woodblock print": "a woodblock print", "Lithograph": "a color lithograph print", "Digital vector": "a digital vector graphic",
        "Digital painting": "a digital painting", "Collage": "a paper cut collage", "Screen print": "a screen print with flat ink layers", "3D render": "a 3d render",
        "Gouache": "a gouache painting", "Pastel": "a pastel drawing",
        "Shallow depth of field": "a photo with a blurred background and shallow depth of field", "Long exposure": "a long exposure photograph with motion trails",
        "Wide angle": "a wide angle photograph", "Macro": "a macro close-up photograph", "Studio photography": "a studio photograph with controlled lighting",
        "Film photography": "a photograph on grainy film", "Aerial photography": "an aerial photograph"},
    "subject": {
        "Woman": "a picture of a woman", "Man": "a picture of a man", "Child": "a picture of a child", "Couple": "a picture of a couple", "Crowd": "a picture of a group of people",
        "Animal": "a picture of an animal", "Bird": "a picture of a bird", "Horse": "a picture of a horse", "Cat": "a picture of a cat", "Dog": "a picture of a dog",
        "Flowers": "a picture of flowers", "Plants": "a picture of plants and leaves", "Landscape": "a picture of a natural landscape", "Mountains": "a picture of mountains",
        "Sea": "a picture of the sea or a ship", "City": "a picture of a city street", "Building": "a picture of a building", "Interior": "a picture of a room interior",
        "Vehicle": "a picture of a car or vehicle", "Aircraft": "a picture of an airplane", "Food": "a picture of food", "Machine": "a picture of a machine or device",
        "Abstract shapes": "a picture of abstract shapes", "Lettering": "a picture of letters and words", "Mythical creature": "a picture of a mythical creature",
        "Soldier": "a picture of soldiers", "Dancer": "a picture of a dancer", "Musician": "a picture of a musician", "Politician": "a picture of a politician giving a speech",
        "Space": "a picture of space and planets", "Interface": "a picture of a user interface", "Clothing": "a picture of a fashion outfit", "Map": "a picture of a map"},
    "mood": {
        "Playful": "a playful cheerful image", "Dramatic": "a dramatic intense image", "Calm": "a calm peaceful image", "Melancholic": "a sad melancholic image",
        "Mysterious": "a dark mysterious image", "Elegant": "an elegant refined image", "Energetic": "an energetic dynamic image", "Romantic": "a romantic tender image",
        "Humorous": "a funny humorous image", "Nostalgic": "a nostalgic old-fashioned image", "Serious": "a serious formal image", "Whimsical": "a whimsical fairy tale image",
        "Heroic": "a heroic patriotic image", "Clean": "a clean professional image", "Dreamy": "a dreamy soft image"},
    "lighting": {
        "Dramatic lighting": "an image with dramatic high contrast lighting", "Soft lighting": "an image with soft diffused light", "Golden hour": "an image with warm golden sunset light",
        "Night light": "an image of a night scene", "Bright daylight": "an image in bright daylight", "Backlit": "an image with backlight and silhouettes",
        "Neon": "an image with neon lights", "Flat lighting": "an image with flat even lighting and no shadows", "Studio lighting": "an image lit in a studio"},
    "texture": {
        "Paper": "an image with an aged paper texture", "Grain": "an image with grainy noise texture", "Smooth": "an image with smooth clean surfaces",
        "Brushwork": "an image with visible brush strokes", "Hatching": "an image with cross-hatching lines", "Halftone": "an image with halftone print dots",
        "Fabric": "an image with a woven fabric texture", "Glossy": "an image with glossy shiny surfaces", "Rough": "an image with a rough weathered texture"},
    "typography": {
        "No text": "an image without any text", "Prominent lettering": "an image dominated by large lettering", "Serif type": "an image with elegant serif text",
        "Sans-serif type": "an image with bold sans-serif text", "Hand lettering": "an image with hand-drawn lettering", "Small caption": "an image with a small caption below"},
    "culture": {
        "Japanese": "traditional japanese art", "Chinese": "traditional chinese art", "Indian": "traditional indian art", "Persian": "persian or islamic art",
        "African": "traditional african art", "French": "french belle epoque art", "British": "british victorian art", "American": "american mid-century art",
        "Russian": "russian or soviet art", "German": "german expressionist art", "Italian": "italian renaissance art", "Mexican": "mexican folk art", "Dutch": "dutch golden age art"},
    "design": {
        "Bold outlines": "artwork with bold black outlines", "Limited palette": "artwork with a limited color palette", "Vivid colour": "artwork with bright vivid colors",
        "Muted colour": "artwork with muted desaturated colors", "Monochrome": "a black and white artwork", "High detail": "artwork with intricate detail",
        "Decorative border": "artwork with a decorative border frame", "Gradient": "artwork with smooth color gradients", "Pattern fill": "artwork filled with patterns",
        "Dark background": "artwork on a dark background", "White background": "artwork on a plain white background"},
    "use_case": {
        "Magazine article": "an illustration for a magazine article", "Book cover": "an image for a book cover", "Website hero": "an image for a website header",
        "Fintech website": "an illustration about money, banking or finance", "Poster": "an image for a poster", "Packaging": "an image for product packaging",
        "Children's content": "an image for a children's story", "Travel campaign": "an image for a travel advertisement", "Fashion lookbook": "an image for a fashion catalogue",
        "Healthcare": "an illustration about medicine or health", "Technology": "an illustration about technology", "Education": "an educational illustration",
        "Music and events": "an image for a music event", "Food brand": "an image for a food brand", "Wall art": "an image for a decorative wall print"},
}

# Measured on real images with synthetic overlays: a margin above 0.025 flagged
# about half of the marked images and none of the clean ones, so it is only good
# enough to ask for a second look, never to discard an image.
WATERMARK = ["a stock photo with a watermark", "watermark text repeated across the image", "shutterstock watermark",
             "image with a transparent watermark overlay"]
NOT_WATERMARK = ["an image", "a photo", "an illustration", "a poster with text", "a page with writing", "a drawing with a signature", "a painting"]
WATERMARK_MARGIN = 0.025
# The picture model blurs neighbouring traditions; the source's own words settle it.
CONTRADICTED_BY = {"Japanese": ["china", "chinese", "korea", "korean", "suzhou", "beijing", "shanghai", "qing dynasty", "ming dynasty"]}

PHOTO_TECHNIQUES = {"Shallow depth of field", "Long exposure", "Wide angle", "Macro", "Studio photography", "Film photography", "Aerial photography"}
WATERMARK_HOSTS = ("shutterstock", "gettyimages", "istockphoto", "alamy", "dreamstime", "123rf", "depositphotos", "stock.adobe")
