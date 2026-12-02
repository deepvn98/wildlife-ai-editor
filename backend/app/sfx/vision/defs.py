"""Class lists and prompt templates of the picture analysis (fixed; they are part of the analysis version)."""
SPECIES = ["lion", "buffalo", "zebra", "elephant", "hyena", "leopard", "wildebeest", "antelope", "giraffe", "domestic cow", "dog", "bear", "bird",
           "cheetah", "wild_dog", "horse", "goat", "pig", "fox", "hippo", "crocodile", "baboon", "otter", "no animal"]
# the words the picture model is asked about (the code "wild_dog" is what the rest of the Sound Designer uses; the model needs a phrase)
PROMPT_NAME = {"wild_dog": "wild dog", "hippo": "hippopotamus"}
SPECIES_PROMPT = [PROMPT_NAME.get(s, s) for s in SPECIES]
SURF = ["dry grass", "green grass", "bare soil", "wet mud", "shallow water", "sand", "rocks", "dead leaves"]
ACT = ["walking", "running", "standing still", "lying down", "drinking water", "snarling with open mouth", "fighting"]
T_SP = "a photo of a {}."
T_SU = "a photo of {} on the ground."
T_AC = "a photo of a wild animal {}."
PRESENCE_ANIMAL = ["a photo of a wild animal", "a close-up photo of an animal's legs and hooves", "a close-up photo of an animal's face", "a close-up photo of animal fur", "a photo of a herd of animals", "a photo of a bird"]
PRESENCE_NONANIMAL = ["a photo of an empty landscape with no animals", "a photo of tall grass", "a photo of a river bank", "a photo of the sky and clouds", "a photo of trees", "a photo of water surface", "a photo of dry ground"]
WATER_PROMPTS = ["a river or lake with water", "a muddy watering hole with animals standing in water", "an animal standing in shallow water", "dry land with no water", "the sky and clouds", "an animal close-up"]
# young animals (own, new in the integration): the score is the share of the young prompts against the adult prompts, on the animals crop
CUB_YOUNG = ["a photo of a lion cub", "a photo of a young lion cubs playing", "a photo of a baby animal with its mother"]
CUB_ADULT = ["a photo of an adult lion", "a photo of a lioness", "a photo of an adult wild animal"]
MODEL_SIGLIP = "google/siglip-base-patch16-224"
GROUP_OF = {"shallow water": "WATER", "wet mud": "WATER", "dry grass": "GRASS", "green grass": "GRASS", "bare soil": "SAND", "sand": "SAND", "dead leaves": "GRASS"}
HOOF = {"wildebeest", "zebra", "buffalo", "antelope", "horse", "goat", "pig"}
PAW = {"lion", "leopard", "cheetah", "hyena", "wild_dog", "dog", "fox", "bear"}
ANALYSIS_VERSION = "sfx-vision-3"   # 3: ten more species (cheetah, wild dog, horse, goat, pig, fox, hippo, crocodile, baboon, otter)
