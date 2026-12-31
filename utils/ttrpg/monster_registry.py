"""
monster_registry.py — Aethelgard Bestiary
==========================================
~120 monsters across 6 tiers, heavily inspired by Final Fantasy V.
ADAPTED to Aethelgard's lore: Whisperwood, Aeridor ruins, trade road, etc.

Stat guide:
  hp       — hit points
  attack   — flat bonus added to damage roll (1d6 + attack // 2)
  defense  — AC equivalent; player must beat this to land a hit
  xp       — awarded on defeat (split among party)
  gil      — gold dropped
  tier     — trivial / easy / medium / hard / deadly / boss
  desc     — fed to Kaia for narration flavor

Defense formula reference:
  Player effective DEF = 10 + DEX mod + armor bonus
  So DEF 8 = most players hit easily. DEF 18 = only strong builds connect.
"""



MONSTERS = {
    'goblin': {'name': 'Goblin', 'hp': 16, 'attack': 3, 'defense': 10, 'xp': 25, 'gil': 6, 'tier': 'trivial', 'desc': 'A scrappy green-skinned scavenger armed with a chipped blade. Bold in numbers, cowardly alone.'},
    'goblin_guard': {'name': 'Goblin Guard', 'hp': 18, 'attack': 3, 'defense': 11, 'xp': 30, 'gil': 8, 'tier': 'trivial', 'desc': "A goblin that found a dented shield somewhere. It's more annoying than dangerous."},
    'bat': {'name': 'Vampire Bat', 'hp': 10, 'attack': 3, 'defense': 11, 'xp': 20, 'gil': 3, 'tier': 'trivial', 'desc': 'A blood-draining cave bat. Evasive and quick. Fragile if you can hit it.'},
    'flan': {'name': 'Flan', 'hp': 20, 'attack': 2, 'defense': 9, 'xp': 20, 'gil': 5, 'tier': 'trivial', 'desc': 'A gelatinous pudding creature. Slow and dim. Blunt weapons bounce off it uselessly.'},
    'black_flan': {'name': 'Black Flan', 'hp': 20, 'attack': 3, 'defense': 10, 'xp': 25, 'gil': 6, 'tier': 'trivial', 'desc': 'A darker, denser variant of the common flan. Leaves a staining residue on anything it touches.'},
    'moldwynd': {'name': 'Moldwynd', 'hp': 12, 'attack': 3, 'defense': 11, 'xp': 18, 'gil': 4, 'tier': 'trivial', 'desc': "A wisp of wind and spore. It doesn't so much attack as drift into you at speed."},
    'elf_toad': {'name': 'Elf Toad', 'hp': 14, 'attack': 2, 'defense': 10, 'xp': 15, 'gil': 3, 'tier': 'trivial', 'desc': 'An oversized toad with faintly luminescent skin. Its croak is disorienting at close range.'},
    'killer_bee': {'name': 'Killer Bee', 'hp': 8, 'attack': 3, 'defense': 11, 'xp': 20, 'gil': 2, 'tier': 'trivial', 'desc': 'Fast, venomous, and small enough to be maddening. Usually comes in groups.'},
    'microchu': {'name': 'Microchu', 'hp': 10, 'attack': 3, 'defense': 11, 'xp': 22, 'gil': 4, 'tier': 'trivial', 'desc': 'A tiny cactus creature that peppers you with needle-fine spines and then scurries off.'},
    'sahagin': {'name': 'Sahagin', 'hp': 18, 'attack': 3, 'defense': 11, 'xp': 28, 'gil': 7, 'tier': 'trivial', 'desc': 'A fish-man that haunts the Tricklebrook and the soggy edges of the Whisperwood. Smells terrible.'},
    'stroper': {'name': 'Stroper', 'hp': 15, 'attack': 3, 'defense': 11, 'xp': 25, 'gil': 5, 'tier': 'trivial', 'desc': 'A many-limbed thing that clings to cave ceilings. Drops on you when you walk underneath.'},
    'blood_slime': {'name': 'Blood Slime', 'hp': 18, 'attack': 3, 'defense': 9, 'xp': 20, 'gil': 4, 'tier': 'trivial', 'desc': 'A crimson ooze that seeps under doors and through cracks. It digests things slowly and completely.'},
    'crew_dust': {'name': 'Crew Dust', 'hp': 12, 'attack': 3, 'defense': 11, 'xp': 18, 'gil': 3, 'tier': 'trivial', 'desc': 'A floating cloud of animate ash, remnant of something burned long ago.'},
    'grat': {'name': 'Grat', 'hp': 14, 'attack': 3, 'defense': 10, 'xp': 18, 'gil': 4, 'tier': 'trivial', 'desc': 'A tentacled plant creature that roots itself near water and grabs passing legs.'},
    'nutkin': {'name': 'Nutkin', 'hp': 8, 'attack': 2, 'defense': 10, 'xp': 12, 'gil': 2, 'tier': 'trivial', 'desc': 'An oversized squirrel with a mean disposition and a habit of hoarding sharp things.'},
    'forest_boar': {'name': 'Forest Boar', 'hp': 18, 'attack': 3, 'defense': 10, 'xp': 24, 'gil': 8, 'tier': 'trivial', 'desc': 'A tusked pig that charges when startled. Startles easily.'},
    'snipper': {'name': 'Snipper', 'hp': 18, 'attack': 3, 'defense': 11, 'xp': 22, 'gil': 6, 'tier': 'trivial', 'desc': 'A large crab that wandered far from any water. Confused and aggressive.'},
    'myconid': {'name': 'Myconid', 'hp': 16, 'attack': 3, 'defense': 10, 'xp': 20, 'gil': 5, 'tier': 'trivial', 'desc': 'A walking mushroom creature that releases confusion spores when struck.'},
    'mud_flan': {'name': 'Mud Flan', 'hp': 20, 'attack': 2, 'defense': 9, 'xp': 22, 'gil': 5, 'tier': 'trivial', 'desc': 'A flan variant made of mud rather than gelatine. Slower, dirtier, equally unpleasant.'},
    'leaf_bunny': {'name': 'Leaf Bunny', 'hp': 6, 'attack': 3, 'defense': 11, 'xp': 15, 'gil': 3, 'tier': 'trivial', 'desc': 'A small creature that looks harmless. Bites hard and bolts. Usually gone before you can react.'},
    'thorn_lizard': {'name': 'Thorn Lizard', 'hp': 16, 'attack': 3, 'defense': 11, 'xp': 22, 'gil': 4, 'tier': 'trivial', 'desc': 'A relative of the lizardman that never outgrew its spikes. Hard to grab.'},
    'snow_bunny': {'name': 'Snow Bunny', 'hp': 6, 'attack': 2, 'defense': 11, 'xp': 15, 'gil': 4, 'tier': 'trivial', 'desc': 'A white rabbit with eyes like chips of ice. Incredibly fast. Bites when cornered. Winter only.'},
    'ice_wisp': {'name': 'Ice Wisp', 'hp': 8, 'attack': 3, 'defense': 11, 'xp': 22, 'gil': 0, 'tier': 'trivial', 'desc': 'A floating light that appears on frozen nights. Cold radiates from it. Drops nothing.'},
    'bloom_creeper': {'name': 'Bloom Creeper', 'hp': 15, 'attack': 3, 'defense': 10, 'xp': 28, 'gil': 5, 'tier': 'trivial', 'desc': 'A vine creature that only mobilizes in spring when new growth gives it reach. Smells like flowers. Strangles things.'},
    'summer_hornet': {'name': 'Summer Hornet', 'hp': 9, 'attack': 3, 'defense': 11, 'xp': 25, 'gil': 2, 'tier': 'trivial', 'desc': 'A hornet the size of a fist. Summer heat makes them aggressive. Nests near the Whisperwood edge in July and August.'},
    'wisp': {'name': "Will-o'-Wisp", 'hp': 10, 'attack': 3, 'defense': 11, 'xp': 22, 'gil': 0, 'tier': 'trivial', 'desc': 'A floating light. It draws you off the path and then attacks. Classic. Drops nothing.'},
    'shadow_hound': {'name': 'Shadow Hound', 'hp': 16, 'attack': 3, 'defense': 11, 'xp': 28, 'gil': 6, 'tier': 'trivial', 'desc': 'A dog-shaped shadow that has developed opinions about territory.'},
    'fire_beetle': {'name': 'Fire Beetle', 'hp': 14, 'attack': 3, 'defense': 10, 'xp': 18, 'gil': 3, 'tier': 'trivial', 'desc': 'A beetle the size of a dog with a glowing thorax. Bites leave minor burns. Common near warm rocks.'},
    'large_bat': {'name': 'Large Bat', 'hp': 12, 'attack': 3, 'defense': 11, 'xp': 16, 'gil': 2, 'tier': 'trivial', 'desc': "A bat with a wingspan wider than a man's arms. Echolocation makes it hard to surprise."},
    'gnoll_pup': {'name': 'Gnoll Pup', 'hp': 18, 'attack': 3, 'defense': 11, 'xp': 22, 'gil': 5, 'tier': 'trivial', 'desc': 'A young hyena-man. Scrawny and mean. Already knows how to hold a weapon.'},
    'decaying_skeleton': {'name': 'Decaying Skeleton', 'hp': 15, 'attack': 3, 'defense': 9, 'xp': 16, 'gil': 3, 'tier': 'trivial', 'desc': "Barely held together by old magic. Falls apart if hit hard enough. Reassembles if you don't finish it."},
    'spiderling': {'name': 'Spiderling', 'hp': 8, 'attack': 3, 'defense': 11, 'xp': 20, 'gil': 2, 'tier': 'trivial', 'desc': 'A young forest spider. Fast, venomous, and angry about being small.'},
    'hornet': {'name': 'Hornet', 'hp': 10, 'attack': 3, 'defense': 11, 'xp': 18, 'gil': 2, 'tier': 'trivial', 'desc': 'A wasp the length of a forearm. Stings paralyze smaller creatures. You are not a smaller creature. Probably.'},
    'imp': {'name': 'Imp', 'hp': 12, 'attack': 3, 'defense': 11, 'xp': 24, 'gil': 6, 'tier': 'trivial', 'desc': 'A tiny devil-creature with bat wings. Throws sparks and insults. Annoying beyond its threat level.'},
    'leg_eater': {'name': 'Leg Eater', 'hp': 16, 'attack': 3, 'defense': 10, 'xp': 18, 'gil': 4, 'tier': 'trivial', 'desc': 'A carnivorous plant that snaps at ankles. Sessile until you step on it.'},
    'wererat': {'name': 'Wererat', 'hp': 14, 'attack': 3, 'defense': 11, 'xp': 20, 'gil': 5, 'tier': 'trivial', 'desc': 'A rat that walks upright and carries a shiv. Found near sewers and basements. Clever enough to ambush.'},
    'kobold': {'name': 'Kobold', 'hp': 15, 'attack': 3, 'defense': 10, 'xp': 20, 'gil': 4, 'tier': 'trivial', 'desc': 'A small, reptilian humanoid. Draconic in lineage, but cowardly in practice. Usually found in large, annoying numbers.'},
    'giant_rat_mtg': {'name': 'Giant Rat', 'hp': 12, 'attack': 3, 'defense': 9, 'xp': 15, 'gil': 2, 'tier': 'trivial', 'desc': 'An unnaturally large rodent. Its bite is infectious and its hunger is bottomless.'},
    'goblin_guide': {'name': 'Goblin Guide', 'hp': 18, 'attack': 3, 'defense': 11, 'xp': 25, 'gil': 6, 'tier': 'trivial', 'desc': "A frantic goblin that knows the shortcuts. It'll lead you straight to your doom if you aren't careful."},
    'llanowar_scout': {'name': 'Llanowar Scout', 'hp': 16, 'attack': 3, 'defense': 11, 'xp': 18, 'gil': 3, 'tier': 'trivial', 'desc': 'An elf from a distant woodland. Skilled in woodcraft and defensive strikes.'},
    'cave_crawler': {'name': 'Cave Crawler', 'hp': 14, 'attack': 3, 'defense': 11, 'xp': 20, 'gil': 4, 'tier': 'trivial', 'desc': 'A multi-legged insectoid that clings to cave ceilings. Drops on unsuspecting prey.'},
    'slime': {'name': 'Slime', 'hp': 10, 'attack': 2, 'defense': 11, 'xp': 12, 'gil': 1, 'tier': 'trivial', 'desc': 'A quiver of jelly. Hard to hurt with a blade, but weak to almost everything else.'},
    'stirge': {'name': 'Stirge', 'hp': 8, 'attack': 3, 'defense': 11, 'xp': 15, 'gil': 2, 'tier': 'trivial', 'desc': 'A winged insect-bird that drains blood. They are rarely alone.'},
    'giant_centipede': {'name': 'Giant Centipede', 'hp': 12, 'attack': 3, 'defense': 11, 'xp': 18, 'gil': 3, 'tier': 'trivial', 'desc': 'A massive multi-legged horror. Its mandibles drip with a numbing toxin.'},
    'mudbrawler': {'name': 'Mudbrawler', 'hp': 18, 'attack': 3, 'defense': 9, 'xp': 20, 'gil': 4, 'tier': 'trivial', 'desc': 'A goblinoid creature that thrives in filth and chaos. It fights with clumsy but heavy strikes.'},
    'homunculus': {'name': 'Homunculus', 'hp': 10, 'attack': 3, 'defense': 11, 'xp': 15, 'gil': 2, 'tier': 'trivial', 'desc': "A tiny, artificial humanoid. It follows its master's telepathic commands with eerie precision."},
    'vegepygmy': {'name': 'Vegepygmy', 'hp': 15, 'attack': 3, 'defense': 11, 'xp': 20, 'gil': 3, 'tier': 'trivial', 'desc': 'A fungal creature spawned from the remains of others. It communicates through rhythmic thumping.'},
    'xvart': {'name': 'Xvart', 'hp': 12, 'attack': 3, 'defense': 10, 'xp': 18, 'gil': 4, 'tier': 'trivial', 'desc': 'A small, blue-skinned humanoid that worships a minor god of thievery. They are greedy and paranoid.'},
    'mud_element': {'name': 'Mud Element', 'hp': 20, 'attack': 3, 'defense': 9, 'xp': 22, 'gil': 3, 'tier': 'trivial', 'desc': 'A sludge-like creature that slows anyone who steps into its reach.'},
    'hand_axe_goblin': {'name': 'Hand Axe Goblin', 'hp': 20, 'attack': 3, 'defense': 11, 'xp': 28, 'gil': 7, 'tier': 'trivial', 'desc': 'A goblin with better equipment and worse manners. Throws hand axes before charging.'},
    'skeleton_archer': {'name': 'Skeleton Archer', 'hp': 20, 'attack': 3, 'defense': 11, 'xp': 35, 'gil': 8, 'tier': 'trivial', 'desc': 'A skeleton that still remembers how to draw a bow. Its aim is disturbingly good.'},
    'skeleton': {'name': 'Skeleton', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 45, 'gil': 8, 'tier': 'easy', 'desc': 'Animated bone. Slow, relentless. Takes reduced damage from slashing weapons. Fire works.'},
    'zombie': {'name': 'Zombie', 'hp': 42, 'attack': 5, 'defense': 9, 'xp': 40, 'gil': 5, 'tier': 'easy', 'desc': 'A shambling corpse. Nearly unstoppable through attrition alone. Burns well.'},
    'ghoul': {'name': 'Ghoul', 'hp': 35, 'attack': 5, 'defense': 10, 'xp': 50, 'gil': 10, 'tier': 'easy', 'desc': "A grave-robber's nightmare. Fast for undead, and it remembers how to use its hands."},
    'wolf': {'name': 'Dire Wolf', 'hp': 28, 'attack': 5, 'defense': 10, 'xp': 45, 'gil': 8, 'tier': 'easy', 'desc': 'A large ash-grey wolf with black eyes. Hunts in packs. Faster than it looks.'},
    'ghost': {'name': 'Ghost', 'hp': 20, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 0, 'tier': 'easy', 'desc': 'A flickering translucent figure. Hard to hit. Cold radiates outward from it. Drops nothing.'},
    'black_goblin': {'name': 'Black Goblin', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 48, 'gil': 10, 'tier': 'easy', 'desc': 'A smarter, meaner cousin of the common goblin. Carries poison on its blade.'},
    'cockatrice': {'name': 'Cockatrice', 'hp': 25, 'attack': 5, 'defense': 10, 'xp': 52, 'gil': 12, 'tier': 'easy', 'desc': "A two-legged bird with a snake's tail and a petrifying gaze. Keep your eyes down."},
    'steel_bat': {'name': 'Steel Bat', 'hp': 22, 'attack': 5, 'defense': 10, 'xp': 50, 'gil': 5, 'tier': 'easy', 'desc': 'A bat with hide like hammered iron. Its wing-buffets hit harder than they should.'},
    'gigas': {'name': 'Gigas', 'hp': 50, 'attack': 5, 'defense': 10, 'xp': 60, 'gil': 15, 'tier': 'easy', 'desc': 'A dim-witted giant barely taller than a man. More momentum than malice.'},
    'lizardman': {'name': 'Lizardman', 'hp': 38, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 12, 'tier': 'easy', 'desc': 'An armored reptilian warrior. Disciplined, moves in squads, fights without ego.'},
    'harpy': {'name': 'Harpy', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 60, 'gil': 10, 'tier': 'easy', 'desc': 'A winged woman with talons. Attacks from above, retreats before you close distance.'},
    'pink_puff': {'name': 'Pink Puff', 'hp': 20, 'attack': 4, 'defense': 10, 'xp': 65, 'gil': 50, 'tier': 'easy', 'desc': "A rosy floating creature that looks harmless. It's mostly harmless. But it's full of gil for some reason."},
    'moth': {'name': 'Skull Eater', 'hp': 10, 'attack': 5, 'defense': 10, 'xp': 70, 'gil': 30, 'tier': 'easy', 'desc': 'Tiny, incredibly fast, and vicious. Almost impossible to hit. If you manage it, it was worth it.'},
    'sea_snake': {'name': 'Sea Snake', 'hp': 32, 'attack': 5, 'defense': 10, 'xp': 50, 'gil': 9, 'tier': 'easy', 'desc': "Found near the Tricklebrook and any standing water. Faster in mud than you'd expect."},
    'bandit': {'name': 'Road Bandit', 'hp': 35, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 20, 'tier': 'easy', 'desc': "A desperate man with a blade. The trade road made him this way. He's made his choice."},
    'bandit_captain': {'name': 'Bandit Captain', 'hp': 85, 'attack': 9, 'defense': 10, 'xp': 320, 'gil': 150, 'tier': 'hard', 'desc': 'The ruthless commander of the Trade Road blockade. Wields twin poisoned daggers and wears reinforced brigandine.'},
    'frost_wolf': {'name': 'Frost Wolf', 'hp': 32, 'attack': 5, 'defense': 10, 'xp': 50, 'gil': 10, 'tier': 'easy', 'desc': 'A pale grey wolf with ice-rimed fur. Hunts alone in winter when the pack disperses. Faster than its summer cousin.'},
    'snow_bandit': {'name': 'Desperate Bandit', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 52, 'gil': 18, 'tier': 'easy', 'desc': 'A road bandit in winter furs. Hungrier and less careful than his summer counterpart. Will fight harder.'},
    'antler_stag': {'name': 'Antler Stag', 'hp': 35, 'attack': 5, 'defense': 10, 'xp': 45, 'gil': 12, 'tier': 'easy', 'desc': 'An enormous stag driven to the forest edge by autumn hunger. Antlers like branches. Not aggressive — until it is.'},
    'gnoll': {'name': 'Gnoll', 'hp': 35, 'attack': 5, 'defense': 10, 'xp': 48, 'gil': 12, 'tier': 'easy', 'desc': 'A full-grown hyena-man. Hunts in packs. Laughs before it charges. The laugh is worse.'},
    'orc_pawn': {'name': 'Orc Pawn', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 42, 'gil': 9, 'tier': 'easy', 'desc': 'An orc foot soldier. Disciplined, armored, and expendable. There are always more.'},
    'orc_centurion': {'name': 'Orc Centurion', 'hp': 40, 'attack': 5, 'defense': 10, 'xp': 58, 'gil': 14, 'tier': 'easy', 'desc': 'An orc officer. Better armor, better weapon, worse attitude. Commands squads of pawns.'},
    'basilisk': {'name': 'Basilisk', 'hp': 38, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 15, 'tier': 'easy', 'desc': 'An eight-legged reptile with a petrifying gaze. Keep your shield up and your eyes down.'},
    'bomb': {'name': 'Bomb', 'hp': 25, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 10, 'tier': 'easy', 'desc': 'A floating sphere of compressed fire. It gets bigger when you hit it. Then it explodes.'},
    'coeurl': {'name': 'Coeurl', 'hp': 34, 'attack': 5, 'defense': 10, 'xp': 52, 'gil': 12, 'tier': 'easy', 'desc': 'A panther-like predator with whip-like whiskers that discharge lightning. Silent until it strikes.'},
    'grenade': {'name': 'Grenade', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 58, 'gil': 12, 'tier': 'easy', 'desc': 'A bomb that has been burning long enough to develop opinions. Larger, angrier, redder.'},
    'pugil': {'name': 'Pugil', 'hp': 28, 'attack': 5, 'defense': 10, 'xp': 45, 'gil': 8, 'tier': 'easy', 'desc': 'A carnivorous fish that has grown legs and a foul temper. Found near Tricklebrook. Surprisingly fast on land.'},
    'revenant': {'name': 'Revenant', 'hp': 40, 'attack': 5, 'defense': 10, 'xp': 52, 'gil': 0, 'tier': 'easy', 'desc': 'An undead warrior with enough memory to hold a grudge. Attacks with purpose, not instinct.'},
    'gnoll_hunter': {'name': 'Gnoll Hunter', 'hp': 45, 'attack': 5, 'defense': 10, 'xp': 60, 'gil': 15, 'tier': 'easy', 'desc': 'A gnoll that has mastered the bow. It tracks its prey for miles before striking from the shadows.'},
    'bugbear': {'name': 'Bugbear', 'hp': 50, 'attack': 5, 'defense': 10, 'xp': 75, 'gil': 20, 'tier': 'easy', 'desc': 'A hulking, hairy goblinoid. Surprisingly stealthy for its size. Hits with the force of a falling tree.'},
    'rust_monster': {'name': 'Rust Monster', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 65, 'gil': 0, 'tier': 'easy', 'desc': 'An insect-like creature that feeds on metal. Your armor is looking quite delicious to it.'},
    'harpy_dd': {'name': 'Greater Harpy', 'hp': 40, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 12, 'tier': 'easy', 'desc': 'A creature with the upper body of a woman and the lower body of a bird. Its song lures travelers to their deaths.'},
    'vampire_nighthawk': {'name': 'Vampire Nighthawk', 'hp': 35, 'attack': 5, 'defense': 10, 'xp': 80, 'gil': 18, 'tier': 'easy', 'desc': 'A winged predator that drains the life of its victims. It strikes with precision and lethal intent.'},
    'kenku': {'name': 'Kenku', 'hp': 30, 'attack': 5, 'defense': 10, 'xp': 50, 'gil': 15, 'tier': 'easy', 'desc': 'A flightless bird-man. They mimic sounds to lure prey and communicate in whistles and clicks.'},
    'lizardfolk_dd': {'name': 'Lizardfolk', 'hp': 45, 'attack': 5, 'defense': 10, 'xp': 65, 'gil': 12, 'tier': 'easy', 'desc': 'Cold-blooded warriors of the swamp. They are efficient hunters and scavengers.'},
    'thri_kreen': {'name': 'Thri-Kreen', 'hp': 38, 'attack': 5, 'defense': 10, 'xp': 70, 'gil': 10, 'tier': 'easy', 'desc': 'An insectoid nomad with four arms. They are masters of the desert and waste.'},
    'sea_serpent_ff': {'name': 'Sea Serpent', 'hp': 50, 'attack': 5, 'defense': 10, 'xp': 85, 'gil': 25, 'tier': 'easy', 'desc': 'A smaller cousin of the great dragons. It haunts the coastal waters and river mouths.'},
    'grimlock': {'name': 'Grimlock', 'hp': 40, 'attack': 5, 'defense': 10, 'xp': 60, 'gil': 15, 'tier': 'easy', 'desc': 'A blind, stone-skinned humanoid from the deep underground. It senses vibrations with uncanny accuracy.'},
    'skum': {'name': 'Skum', 'hp': 35, 'attack': 5, 'defense': 10, 'xp': 55, 'gil': 12, 'tier': 'easy', 'desc': 'A warped, aquatic slave of the aboleths. It is a creature of pure, mindless servitude.'},
    'troglodyte': {'name': 'Troglodyte', 'hp': 42, 'attack': 5, 'defense': 10, 'xp': 65, 'gil': 10, 'tier': 'easy', 'desc': 'A lizard-like subterranean dweller. Its stench is so foul it can weaken the strongest warriors.'},
    'zu_ff': {'name': 'Zu', 'hp': 50, 'attack': 5, 'defense': 10, 'xp': 90, 'gil': 30, 'tier': 'easy', 'desc': 'A giant bird of prey that can snatch up a horse in its talons. Its wings create gale-force gusts.'},
    'gargoyle': {'name': 'Gargoyle', 'hp': 60, 'attack': 7, 'defense': 12, 'xp': 90, 'gil': 20, 'tier': 'medium', 'desc': 'Stone that moves. Aeridor ruins are full of them. They wait until you touch something.'},
    'ochu': {'name': 'Ochu', 'hp': 80, 'attack': 7, 'defense': 11, 'xp': 100, 'gil': 18, 'tier': 'medium', 'desc': 'A massive carnivorous plant with thrashing vine-arms. Its breath causes nausea at ten feet.'},
    'lamia': {'name': 'Lamia', 'hp': 65, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 30, 'tier': 'medium', 'desc': 'A serpent-woman. Her song carries across the Whisperwood. It makes you want to stand still.'},
    'golem': {'name': 'Stone Golem', 'hp': 100, 'attack': 7, 'defense': 12, 'xp': 120, 'gil': 0, 'tier': 'medium', 'desc': 'A construct of animated Aeridorian stone. Slow. Each step cracks the ground. Magic animates it.'},
    'dhorme_chimera': {'name': 'Dhorme Chimera', 'hp': 70, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 25, 'tier': 'medium', 'desc': "A lion's body, goat head, serpent tail. Three creatures in one bad mood."},
    'dark_wizard': {'name': 'Dark Wizard', 'hp': 55, 'attack': 7, 'defense': 11, 'xp': 120, 'gil': 35, 'tier': 'medium', 'desc': 'A robed figure with hands that emit cold light. Probably human once. Debatable now.'},
    'werewolf': {'name': 'Werewolf', 'hp': 75, 'attack': 7, 'defense': 12, 'xp': 105, 'gil': 15, 'tier': 'medium', 'desc': 'Not a monster by daylight. At night, something else entirely. The Whisperwood makes it worse.'},
    'wyvern': {'name': 'Wyvern', 'hp': 85, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 30, 'tier': 'medium', 'desc': 'A two-legged dragon. Breathes lightning. Territorial. Not fully grown. Worse when cornered.'},
    'abductor': {'name': 'Abductor', 'hp': 65, 'attack': 7, 'defense': 12, 'xp': 100, 'gil': 20, 'tier': 'medium', 'desc': "A floating thing with too many eyes. It doesn't kill — it takes. Where it takes things is unclear."},
    'soldier': {'name': 'Aeridorian Soldier', 'hp': 70, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 25, 'tier': 'medium', 'desc': 'A warrior animated by Aeridorian resonance. It still holds formation. It still remembers orders.'},
    'manticore': {'name': 'Manticore', 'hp': 90, 'attack': 7, 'defense': 12, 'xp': 120, 'gil': 28, 'tier': 'medium', 'desc': "Lion body, human face, scorpion tail. It's smart enough to know it's terrifying."},
    'cray_claw': {'name': 'Cray Claw', 'hp': 80, 'attack': 7, 'defense': 12, 'xp': 105, 'gil': 22, 'tier': 'medium', 'desc': 'An enormous crustacean that crawled up from underground. Its shell deflects most blades.'},
    'mini_satana': {'name': 'Mini Satana', 'hp': 60, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 30, 'tier': 'medium', 'desc': "A small devil-creature. Not powerful. Very fast. Very loud. Calls things you don't want called."},
    'magic_pot': {'name': 'Magic Pot', 'hp': 20, 'attack': 4, 'defense': 12, 'xp': 200, 'gil': 150, 'tier': 'medium', 'desc': "An animated pot that cannot be damaged by ordinary means. If you figure it out, you're rich."},
    'reflect_mage': {'name': 'Reflect Mage', 'hp': 55, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 28, 'tier': 'medium', 'desc': 'A caster with a reflective field. Turns spells back on the caster. Physical attacks still work.'},
    'treant': {'name': 'Treant', 'hp': 100, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 10, 'tier': 'medium', 'desc': 'A walking tree. Patient beyond measure. It was here before the Whisperwood had a name.'},
    'wind_serpent': {'name': 'Wind Serpent', 'hp': 65, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 20, 'tier': 'medium', 'desc': 'A serpent that rides updrafts. It attacks on the dive, vanishing before you can swing back.'},
    'earth_bear': {'name': 'Earth Bear', 'hp': 100, 'attack': 7, 'defense': 12, 'xp': 105, 'gil': 15, 'tier': 'medium', 'desc': 'A massive brown bear with stone-encrusted paws. The Whisperwood deep produces them occasionally.'},
    'alchemist': {'name': 'Rogue Alchemist', 'hp': 50, 'attack': 7, 'defense': 11, 'xp': 120, 'gil': 45, 'tier': 'medium', 'desc': 'A former scholar who went too deep into the ruins. Throws volatile compounds. Unpredictable.'},
    'hill_gigas': {'name': 'Hill Gigas', 'hp': 90, 'attack': 7, 'defense': 12, 'xp': 105, 'gil': 25, 'tier': 'medium', 'desc': "A giant the height of two men. Throws boulders. Not smart enough to aim well, but doesn't need to be."},
    'fire_gigas': {'name': 'Fire Gigas', 'hp': 95, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 30, 'tier': 'medium', 'desc': 'A giant wreathed in flame. The ground chars where it walks. Its fists ignite on impact.'},
    'griffon': {'name': 'Griffon', 'hp': 75, 'attack': 7, 'defense': 12, 'xp': 100, 'gil': 22, 'tier': 'medium', 'desc': "Eagle head, lion body. Nests on the ruins' highest spires. Protective of territory and young."},
    'mindflayer': {'name': 'Mindflayer', 'hp': 60, 'attack': 7, 'defense': 12, 'xp': 125, 'gil': 40, 'tier': 'medium', 'desc': 'A tentacle-faced horror that feeds on thoughts. You forget what you were fighting mid-swing.'},
    'naga': {'name': 'Naga', 'hp': 70, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 28, 'tier': 'medium', 'desc': 'A serpent-bodied woman with a trident and ancient spite. Guards waterways and drowned places.'},
    'ogre': {'name': 'Ogre', 'hp': 85, 'attack': 7, 'defense': 11, 'xp': 95, 'gil': 20, 'tier': 'medium', 'desc': 'A hulking brute with a tree trunk for a weapon. Stupid and strong in exactly that order.'},
    'spectre': {'name': 'Spectre', 'hp': 50, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 0, 'tier': 'medium', 'desc': 'A ghost that has given up on mourning and moved on to malice. Drains warmth from the air.'},
    'troll': {'name': 'Troll', 'hp': 95, 'attack': 7, 'defense': 11, 'xp': 100, 'gil': 18, 'tier': 'medium', 'desc': 'A gangly, grey-skinned brute that regenerates. You have to burn the pieces or they crawl back together.'},
    'dullahan': {'name': 'Dullahan', 'hp': 80, 'attack': 7, 'defense': 12, 'xp': 120, 'gil': 35, 'tier': 'medium', 'desc': 'A headless knight on a headless horse. Carries its skull under one arm. The skull watches you.'},
    'sand_angler': {'name': 'Sand Angler', 'hp': 65, 'attack': 7, 'defense': 12, 'xp': 90, 'gil': 15, 'tier': 'medium', 'desc': 'Buries itself in the road dust and waits. Its mandibles close faster than you can react.'},
    'gelatinous_cube': {'name': 'Gelatinous Cube', 'hp': 60, 'attack': 7, 'defense': 10, 'xp': 80, 'gil': 15, 'tier': 'medium', 'desc': 'A transparent cube of acid and hunger. It moves silent and slow, digesting everything it touches.'},
    'nightmare_mtg': {'undead': True, 'name': 'Nightmare', 'hp': 55, 'attack': 7, 'defense': 12, 'xp': 100, 'gil': 25, 'tier': 'medium', 'desc': 'An undead horse wreathed in dark flames. It leaves scorched hoofprints and the smell of ozone.'},
    'gorgon_dd': {'name': 'Gorgon', 'hp': 60, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 20, 'tier': 'medium', 'desc': 'A scale-covered bull with a breath that turns creatures to stone. Its hide is as hard as iron.'},
    'mimic': {'name': 'Mimic', 'hp': 50, 'attack': 7, 'defense': 12, 'xp': 120, 'gil': 50, 'tier': 'medium', 'desc': 'A creature that takes the form of inanimate objects. Its tongue is sticky and its teeth are numerous.'},
    'air_elemental': {'name': 'Air Elemental', 'hp': 55, 'attack': 7, 'defense': 12, 'xp': 100, 'gil': 10, 'tier': 'medium', 'desc': 'A living whirlwind. It strikes with the force of a hurricane and vanishes as quickly as it appears.'},
    'bulette': {'name': 'Bulette', 'hp': 90, 'attack': 7, 'defense': 12, 'xp': 150, 'gil': 40, 'tier': 'medium', 'desc': "The 'land shark'. It burrows through the earth and leaps out to consume its prey in a single bite."},
    'hook_horror': {'name': 'Hook Horror', 'hp': 75, 'attack': 7, 'defense': 12, 'xp': 120, 'gil': 25, 'tier': 'medium', 'desc': 'An avian-insectoid hybrid that climbs cave walls with massive, hooked claws. It communicates through clicks.'},
    'umber_hulk': {'name': 'Umber Hulk', 'hp': 95, 'attack': 7, 'defense': 12, 'xp': 180, 'gil': 50, 'tier': 'medium', 'desc': 'A massive, ape-like insectoid with eyes that can confuse the mind. It is a master of subterranean ambush.'},
    'owlbear': {'name': 'Owlbear', 'hp': 75, 'attack': 7, 'defense': 12, 'xp': 100, 'gil': 20, 'tier': 'medium', 'desc': 'A feathered horror — part owl, part bear, all fury. It charges through undergrowth without slowing.'},
    'displacer_beast': {'name': 'Displacer Beast', 'hp': 65, 'attack': 7, 'defense': 12, 'xp': 110, 'gil': 25, 'tier': 'medium', 'desc': "A six-legged panther that bends light around itself. It's never quite where it appears to be."},
    'ettercap': {'name': 'Ettercap', 'hp': 55, 'attack': 7, 'defense': 12, 'xp': 90, 'gil': 18, 'tier': 'medium', 'desc': 'A spider-like humanoid that weaves traps of web and malice. Found near Whisperwood nests.'},
    'chimera_dd': {'name': 'Chimera', 'hp': 80, 'attack': 7, 'defense': 12, 'xp': 115, 'gil': 30, 'tier': 'medium', 'desc': 'Three heads, three breaths, one bad attitude. The goat head is the most dangerous — it bites.'},
    'serra_angel': {'name': 'Serra Angel', 'hp': 70, 'attack': 7, 'defense': 12, 'xp': 120, 'gil': 35, 'tier': 'medium', 'desc': 'A radiant winged warrior from a forgotten age. She guards something that no longer exists.'},
    'tonberry': {'name': 'Tonberry', 'hp': 39, 'attack': 7, 'defense': 9, 'xp': 220, 'gil': 150, 'tier': 'hard', 'desc': "Small. Robed. Carries a lantern and a chef's knife. Moves with terrible patience. Its grudge is older than Oakhaven."},
    'malboro': {'name': 'Malboro', 'hp': 58, 'attack': 7, 'defense': 9, 'xp': 200, 'gil': 35, 'tier': 'hard', 'desc': 'A writhing mass of tentacles and mouths. Its breath alone has ended parties. Do not engage at close range.'},
    'dark_knight': {'name': 'Dark Knight', 'hp': 53, 'attack': 7, 'defense': 9, 'xp': 220, 'gil': 80, 'tier': 'hard', 'desc': 'A fallen warrior animated by dark resonance. Fights with ruthless efficiency. Has no interest in mercy.'},
    'iron_giant': {'name': 'Iron Giant', 'hp': 87, 'attack': 7, 'defense': 9, 'xp': 240, 'gil': 60, 'tier': 'hard', 'desc': 'An armored colossus wielding a greatsword. Each strike shakes the ground. It does not pursue. It does not need to.'},
    'jura_aevis': {'name': 'Jura Aevis', 'hp': 63, 'attack': 7, 'defense': 9, 'xp': 210, 'gil': 50, 'tier': 'hard', 'desc': 'A massive bird of prey. Wingspan blocks the sun. Hunts from above and stoops at killing speed.'},
    'magic_dragon': {'name': 'Magic Dragon', 'hp': 70, 'attack': 7, 'defense': 9, 'xp': 230, 'gil': 70, 'tier': 'hard', 'desc': 'A juvenile dragon that has absorbed residual Aeridorian resonance. Its breath has crystalline properties.'},
    'archaeoaevis': {'name': 'Archeoaevis', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 250, 'gil': 80, 'tier': 'hard', 'desc': 'An ancient predator, resurrected by ruin-magic. Not adapted to this era. Angrier for it.'},
    'titan': {'name': 'Titan', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 240, 'gil': 55, 'tier': 'hard', 'desc': 'A creature of pure geological force. The ground shakes when it breathes. It is not attacking you — it simply cannot feel you.'},
    'shadow_dancer': {'name': 'Shadow Dancer', 'hp': 46, 'attack': 7, 'defense': 9, 'xp': 225, 'gil': 65, 'tier': 'hard', 'desc': "A figure made of concentrated shadow. Moves through walls. Strikes from angles that shouldn't exist."},
    'killer_mantis': {'name': 'Killer Mantis', 'hp': 53, 'attack': 7, 'defense': 9, 'xp': 215, 'gil': 45, 'tier': 'hard', 'desc': 'An insect the size of a horse. Its foreclaws are serrated. It waits in the deep undergrowth for exactly as long as necessary.'},
    'skull_knight': {'name': 'Skull Knight', 'hp': 63, 'attack': 7, 'defense': 9, 'xp': 235, 'gil': 75, 'tier': 'hard', 'desc': 'Full plate, no occupant. An animated suit of Aeridorian armor that remembers war.'},
    'minotaur': {'name': 'Minotaur', 'hp': 82, 'attack': 7, 'defense': 9, 'xp': 220, 'gil': 50, 'tier': 'hard', 'desc': 'A bull-headed warrior from deep in the ruins. Powerful, furious, and surprisingly tactical.'},
    'nachtmahr': {'name': 'Nachtmahr', 'hp': 51, 'attack': 7, 'defense': 9, 'xp': 230, 'gil': 60, 'tier': 'hard', 'desc': 'A nightmare given form. It appears at the edge of vision, then closer, then too close. Feeds on fear.'},
    'crystelle': {'name': 'Crystelle', 'hp': 49, 'attack': 7, 'defense': 9, 'xp': 225, 'gil': 90, 'tier': 'hard', 'desc': 'An Aeridorian crystalline construct still running its original directives. Those directives involve harm.'},
    'birostris': {'name': 'Birostris', 'hp': 68, 'attack': 7, 'defense': 9, 'xp': 215, 'gil': 40, 'tier': 'hard', 'desc': 'A two-beaked flying creature the color of storm clouds. Discharges lightning passively.'},
    'page_256': {'name': 'Page 256', 'hp': 25, 'attack': 7, 'defense': 9, 'xp': 300, 'gil': 200, 'tier': 'hard', 'desc': "Something went wrong. Or right. It's unclear. It falls over if you look at it firmly."},
    'veiled_stalker': {'name': 'Veiled Stalker', 'hp': 46, 'attack': 7, 'defense': 9, 'xp': 240, 'gil': 70, 'tier': 'hard', 'desc': 'One of the Veiled — the pale race — but gone wrong. Or gone further. It hunts other Veiled now.'},
    'soil_ghoul': {'name': 'Soil Ghoul', 'hp': 58, 'attack': 7, 'defense': 9, 'xp': 210, 'gil': 30, 'tier': 'hard', 'desc': 'Born from the Broken Mire. The swamp has given it mass and patience and very little else.'},
    'drake': {'name': 'Drake', 'hp': 63, 'attack': 7, 'defense': 9, 'xp': 220, 'gil': 55, 'tier': 'hard', 'desc': 'A wingless dragon. What it lacks in flight it makes up for in sheer armored mass and fire breath.'},
    'medusa': {'name': 'Medusa', 'hp': 49, 'attack': 7, 'defense': 9, 'xp': 230, 'gil': 70, 'tier': 'hard', 'desc': "A woman with snakes for hair and a gaze that turns flesh to stone. Don't look at her face."},
    'ghast': {'name': 'Ghast', 'hp': 53, 'attack': 7, 'defense': 9, 'xp': 200, 'gil': 45, 'tier': 'hard', 'desc': 'A ghoul that has fed enough to evolve. Paralyzing touch, rotting stench, and a hunger that never ends.'},
    'wight': {'name': 'Wight', 'hp': 58, 'attack': 7, 'defense': 9, 'xp': 215, 'gil': 55, 'tier': 'hard', 'desc': 'An undead lord that drains life with a touch. Where it walks, plants wither and animals flee.'},
    'wyrm': {'name': 'Wyrm', 'hp': 73, 'attack': 7, 'defense': 9, 'xp': 240, 'gil': 65, 'tier': 'hard', 'desc': 'An adolescent dragon. Already dangerous. In a century it will be devastating. Best dealt with now.'},
    'spectral_knight': {'undead': True, 'name': 'Spectral Knight', 'hp': 60, 'attack': 7, 'defense': 9, 'xp': 235, 'gil': 80, 'tier': 'hard', 'desc': 'An Aeridorian champion who refused death. Fights with skill perfected over a thousand years of undeath.'},
    'clay_golem': {'name': 'Clay Golem', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 210, 'gil': 30, 'tier': 'hard', 'desc': 'Animated clay given purpose by ancient wards. Slow but utterly relentless. Absorbs blunt damage.'},
    'death_claw': {'name': 'Death Claw', 'hp': 51, 'attack': 7, 'defense': 9, 'xp': 225, 'gil': 50, 'tier': 'hard', 'desc': 'A massive crustacean with claws that can sever a horse. Found in deep cave systems beneath the ruins.'},
    'beholder': {'name': 'Beholder', 'hp': 87, 'attack': 7, 'defense': 9, 'xp': 450, 'gil': 150, 'tier': 'hard', 'desc': 'A floating orb of eyes and madness. Each eye stalk can fire a different deadly ray.'},
    'mind_flayer': {'name': 'Mind Flayer', 'hp': 68, 'attack': 7, 'defense': 9, 'xp': 400, 'gil': 120, 'tier': 'hard', 'desc': 'An illithid master of psionics. It hungers for brains and enslaves the wills of the weak.'},
    'rakshasa': {'name': 'Rakshasa', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 380, 'gil': 200, 'tier': 'hard', 'desc': 'A tiger-headed fiend and master of illusion. Its hands are backwards, and its heart is pure malice.'},
    'iron_giant_ff': {'name': 'Iron Colossus', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 500, 'gil': 250, 'tier': 'hard', 'desc': 'A massive, plate-armored golem with a cleaver the size of a man. It exists only to crush.'},
    'craw_wurm': {'name': 'Craw Wurm', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 350, 'gil': 80, 'tier': 'hard', 'desc': 'A worm so large it can swallow whole wagons. It moves with a crushing weight through the deep forest.'},
    'bone_devil': {'name': 'Bone Devil', 'hp': 82, 'attack': 7, 'defense': 9, 'xp': 420, 'gil': 140, 'tier': 'hard', 'desc': "A skeletal fiend with a stinging tail. It is a merciless enforcer of hell's laws."},
    'death_tyrant': {'undead': True, 'name': 'Death Tyrant', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 600, 'gil': 200, 'tier': 'hard', 'desc': 'An undead beholder. Its eye stalks glow with a sickly red light, and its gaze is the very chill of the grave.'},
    'drider': {'name': 'Drider', 'hp': 73, 'attack': 7, 'defense': 9, 'xp': 450, 'gil': 100, 'tier': 'hard', 'desc': 'A drow transformed into a half-spider monstrosity. It is a cursed weaver of webs and shadow.'},
    'storm_giant': {'name': 'Storm Giant', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 700, 'gil': 300, 'tier': 'hard', 'desc': 'A titan of the heights. It commands the lightning and the thunder with a word.'},
    'balor_dd': {'name': 'Balor', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 1500, 'gil': 1000, 'tier': 'hard', 'desc': 'A towering demon of fire and shadow. It wields a flaming sword and a multi-tailed whip of lightning.'},
    'glabrezu': {'name': 'Glabrezu', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 800, 'gil': 400, 'tier': 'hard', 'desc': 'A demon that tempts with power and wealth, only to crush its victims with its massive claws.'},
    'hezrou': {'name': 'Hezrou', 'hp': 87, 'attack': 7, 'defense': 9, 'xp': 600, 'gil': 200, 'tier': 'hard', 'desc': 'A toad-like demon of filth and disease. Its presence is an affront to the senses.'},
    'marilith': {'name': 'Marilith', 'hp': 98, 'attack': 7, 'defense': 9, 'xp': 1000, 'gil': 600, 'tier': 'hard', 'desc': 'A six-armed serpent demon. She is a master of the blade, striking with a whirlwind of steel.'},
    'vrock': {'name': 'Vrock', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 500, 'gil': 150, 'tier': 'hard', 'desc': 'A vulture-headed demon of greed. Its screech can stun those who witness its horrific dance.'},
    'dire_wolf': {'name': 'Dire Wolf', 'hp': 31, 'attack': 7, 'defense': 9, 'xp': 95, 'gil': 15, 'tier': 'hard', 'desc': 'A wolf the size of a horse. Matted black fur, yellow eyes, and a jaw that can snap bone. Hunts the deep Whisperwood alone. Not the pack animal its smaller cousins are.'},
    'wraith': {'undead': True, 'name': 'Wraith', 'hp': 30, 'attack': 10, 'defense': 10, 'xp': 400, 'gil': 0, 'tier': 'deadly', 'desc': 'A shadow given hunger. It passes through walls and armor alike. Cold radiates from it in waves. What it touches, it drains.'},
    'stone_golem': {'name': 'Greater Stone Golem', 'hp': 45, 'attack': 10, 'defense': 10, 'xp': 450, 'gil': 0, 'tier': 'deadly', 'desc': 'An Aeridorian war construct carved from resonance-hardened granite. Twice the size of the common golem. Each fist strike sends shockwaves through the floor.'},
    'clockwork_guard': {'name': 'Clockwork Guard', 'hp': 40, 'attack': 10, 'defense': 10, 'xp': 420, 'gil': 45, 'tier': 'deadly', 'desc': "An Aeridorian automaton still running on ancient gears and resonance. Its halberd arm never tires. Its patrol route hasn't changed in a thousand years."},
    'behemoth': {'name': 'Behemoth', 'hp': 62, 'attack': 10, 'defense': 10, 'xp': 500, 'gil': 200, 'tier': 'deadly', 'desc': 'A massive horned beast the size of a wagon. Its charge levels walls. It is not the biggest thing in the Whisperwood.'},
    'dragon': {'name': 'Ancient Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 400, 'tier': 'deadly', 'desc': 'A scaled leviathan older than the ruins. Fire breath. Tail crushes steel. It finds you mildly interesting.'},
    'lich': {'name': 'Lich', 'hp': 50, 'attack': 10, 'defense': 10, 'xp': 550, 'gil': 300, 'tier': 'deadly', 'desc': "An undead sorcerer of immense age. Commands the dead as an afterthought. Its touch drains life in a way that isn't metaphorical."},
    'adamantoise': {'name': 'Adamantoise', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 700, 'gil': 500, 'tier': 'deadly', 'desc': 'A mountain-sized tortoise. Shell is effectively impenetrable. Patient. Ancient. Very hard to damage and in no hurry.'},
    'omega': {'name': 'Omega', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1000, 'gil': 1000, 'tier': 'deadly', 'desc': 'A weapon of unknown origin. No history. No motive. No language. It simply destroys. Nobody knows who built it or why.'},
    'shinryu': {'name': 'Shinryu', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 900, 'gil': 800, 'tier': 'deadly', 'desc': "A divine dragon. It doesn't breathe fire — it breathes something older. Looking directly at it is difficult."},
    'exdeath_tree': {'name': 'The Accursed Tree', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 750, 'gil': 400, 'tier': 'deadly', 'desc': 'A massive dead tree at the heart of the deep Whisperwood. It moves. Something is inside it. Something sealed there.'},
    'azulmagia': {'name': 'Azulmagia', 'hp': 70, 'attack': 10, 'defense': 10, 'xp': 650, 'gil': 350, 'tier': 'deadly', 'desc': 'A mage who absorbed too many spells and stopped being a person. Uses everything it has seen against you.'},
    'necrophobe': {'name': 'Necrophobe', 'hp': 57, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 250, 'tier': 'deadly', 'desc': 'Floats. Surrounded by four barrier shields. Fears nothing but death, which it causes constantly.'},
    'gilgamesh': {'name': 'Gilgamesh', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 700, 'gil': 600, 'tier': 'deadly', 'desc': "A wandering warrior with eight arms, each carrying a different weapon. Only one of them is real. He doesn't know which."},
    'apocalypse': {'name': 'Apocalypse', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 750, 'gil': 350, 'tier': 'deadly', 'desc': 'It emerged from the Aeridor ruins during a resonance event. It is what happens when Aeridorian magic goes completely wrong.'},
    'great_behemoth': {'name': 'Great Behemoth', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 650, 'gil': 250, 'tier': 'deadly', 'desc': 'The behemoth you fought before was young. This one is not.'},
    'shadow_lich': {'name': 'Shadow Lich', 'hp': 67, 'attack': 10, 'defense': 10, 'xp': 680, 'gil': 320, 'tier': 'deadly', 'desc': 'A lich that has dissolved its physical form entirely. You cannot stab it. You can only outlast its patience.'},
    'cactuar': {'name': 'Cactuar', 'hp': 50, 'attack': 10, 'defense': 10, 'xp': 500, 'gil': 300, 'tier': 'deadly', 'desc': 'A towering spiny cactus creature. Its needles fire faster than you can blink. Getting close is the hard part.'},
    'antlion': {'name': 'Sand Worm', 'hp': 90, 'attack': 11, 'defense': 11, 'xp': 580, 'gil': 200, 'tier': 'deadly', 'desc': 'An enormous burrowing predator. The ground gives way and then there is sand and darkness and teeth.'},
    'atomos': {'name': 'Atomos', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 620, 'gil': 300, 'tier': 'deadly', 'desc': 'A gravity entity. Vast, slow, and possessing a mouth like a collapsed star. It draws things in.'},
    'king_behemoth': {'name': 'King Behemoth', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 700, 'gil': 300, 'tier': 'deadly', 'desc': 'The apex predator. Horns like battering rams, hide like castle walls. Everything else is prey.'},
    'red_dragon': {'name': 'Red Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 650, 'gil': 350, 'tier': 'deadly', 'desc': 'A mature dragon with scales the color of cooling lava. Its fire breath melts stone.'},
    'frost_dragon': {'name': 'Frost Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 640, 'gil': 340, 'tier': 'deadly', 'desc': 'A dragon of ice and wind. Its breath freezes blood in the veins. Nests in the highest peaks.'},
    'iron_golem': {'name': 'Iron Golem', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 620, 'gil': 200, 'tier': 'deadly', 'desc': 'An Aeridorian war machine of solid iron. Immune to most magic. Hits like a collapsing bridge.'},
    'vampire_lord': {'undead': True, 'name': 'Vampire Lord', 'hp': 65, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 280, 'tier': 'deadly', 'desc': 'An ancient undead aristocrat. Charms, drains, and vanishes. Has been planning this encounter for decades.'},
    'hydra': {'name': 'Hydra', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 650, 'gil': 250, 'tier': 'deadly', 'desc': 'A multi-headed serpent. Cut one head off and two grow back. Fire is the answer, if you can get close enough.'},
    'dark_rider': {'name': 'Dark Rider', 'hp': 70, 'attack': 10, 'defense': 10, 'xp': 680, 'gil': 320, 'tier': 'deadly', 'desc': 'A horseman in black plate that appears on the trade road at midnight. Those who flee say his lance never misses.'},
    'tiamat_avatar': {'name': 'Avatar of Tiamat', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1200, 'gil': 1000, 'tier': 'deadly', 'desc': 'A five-headed dragon aspect. Each head breathes a different form of elemental destruction.'},
    'nicol_bolas_echo': {'name': 'Echo of Nicol Bolas', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1500, 'gil': 0, 'tier': 'deadly', 'desc': 'A fragment of the elder dragon planeswalker. Even a shadow of his brilliance is enough to shatter worlds.'},
    'bahamut_ff': {'name': 'Bahamut', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 2000, 'gil': 1500, 'tier': 'deadly', 'desc': "The King of Dragons. His 'Megaflare' is the stuff of legends and nightmares."},
    'shivan_dragon': {'name': 'Shivan Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1000, 'gil': 500, 'tier': 'deadly', 'desc': 'The master of the Shiv mountains. Its breath is an endless torrent of fire.'},
    'death_knight_dd': {'undead': True, 'name': 'Death Knight', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 900, 'gil': 400, 'tier': 'deadly', 'desc': 'A fallen paladin that has traded its soul for eternal undeath and unholy power.'},
    'ancient_red_dragon': {'name': 'Ancient Red Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 5000, 'gil': 10000, 'tier': 'deadly', 'desc': 'The ultimate incarnation of greed and fire. Its mere presence can scorch the earth for miles.'},
    'tarrasque': {'name': 'The Tarrasque', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 10000, 'gil': 0, 'tier': 'deadly', 'desc': 'A legendary engine of pure destruction. It does not think; it only consumes and destroys.'},
    'kraken_dd': {'name': 'Kraken', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 3000, 'gil': 2000, 'tier': 'deadly', 'desc': 'The terror of the deep. Its tentacles can drag the largest ships to a watery grave.'},
    'demogorgon_echo': {'name': 'Echo of Demogorgon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 4000, 'gil': 0, 'tier': 'deadly', 'desc': 'The Prince of Demons. His two heads, Aameul and Hethradiah, are locked in eternal conflict.'},
    'orcus_aspect': {'name': 'Aspect of Orcus', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 3500, 'gil': 0, 'tier': 'deadly', 'desc': 'The Demon Prince of Undeath. He wields a skull-tipped wand that can extinguish life with a touch.'},
    'grazzt_avatar': {'name': "Avatar of Graz'zt", 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 3000, 'gil': 0, 'tier': 'deadly', 'desc': 'The Dark Prince of Pleasure. He is a master of seduction and strategic cruelty.'},
    'juiblex_shadow': {'name': 'Shadow of Juiblex', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 2500, 'gil': 0, 'tier': 'deadly', 'desc': 'The Faceless Lord. A bubbling mass of slime and eyes that dissolves everything it touches.'},
    'elder_treant': {'name': 'Elder Treant', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 800, 'gil': 200, 'tier': 'boss', 'desc': 'The oldest tree in the Whisperwood. It was a person once, in the Aeridor era. It has not forgotten that either.'},
    'tonberry_king': {'name': 'Tonberry King', 'hp': 75, 'attack': 12, 'defense': 12, 'xp': 900, 'gil': 500, 'tier': 'boss', 'desc': 'You killed enough tonberries that the king noticed. It is very, very slow. You will not be able to run forever.'},
    'vecna_lich_god': {'undead': True, 'name': 'Vecna, the Whispered One', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 5000, 'gil': 0, 'tier': 'boss', 'desc': 'The god of secrets and undeath. He watches from the hollow heart of existence.'},
    'acererak': {'undead': True, 'name': 'Acererak the Eternal', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 4500, 'gil': 0, 'tier': 'boss', 'desc': 'A planes-hopping lich who builds tombs for the sole purpose of harvesting souls.'},
    'chaos_ff1': {'name': 'Chaos', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 6000, 'gil': 0, 'tier': 'boss', 'desc': 'The source of all ruin. A cycle of hatred and power that spans across time.'},
    'zeromus_ff4': {'name': 'Zeromus', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 7000, 'gil': 0, 'tier': 'boss', 'desc': 'The embodiment of pure spite. It does not exist, yet its hatred is absolute.'},
    'lord_soth': {'undead': True, 'name': 'Lord Soth', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 3500, 'gil': 500, 'tier': 'boss', 'desc': 'The Knight of the Rose, now a Death Knight. His word is death, and his touch is the grave.'},
    'exdeath_ff5': {'name': 'Exdeath', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 8000, 'gil': 0, 'tier': 'boss', 'desc': 'A tree born of ancient malice. He seeks to return all to the Void.'},
    'shinryu_ff5': {'name': 'Shinryu', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 12000, 'gil': 5000, 'tier': 'boss', 'desc': 'A dragon from the Rift. He is the master of elemental devastation and cosmic power.'},
    'omega_ff5': {'name': 'Omega', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 10000, 'gil': 0, 'tier': 'boss', 'desc': 'An ancient machine of war. its defense is impenetrable, and its fire is absolute.'},
    'kefka_ascended': {'name': 'Kefka (Ascended)', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 9000, 'gil': 0, 'tier': 'boss', 'desc': 'A mad court mage who has stolen the power of gods. He laughs as the world burns.'},
    'aeridorian_guardian': {'name': 'Aeridorian Guardian', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 850, 'gil': 400, 'tier': 'boss', 'desc': 'The final defense construct of Aeridor. It has been waiting in the deepest vault for a thousand years. It is fully operational.'},
    'the_hooded_figure': {'name': 'The Hooded Figure', 'hp': 87, 'attack': 12, 'defense': 12, 'xp': 1000, 'gil': 0, 'tier': 'boss', 'desc': 'The man from the corner of the Stone Hearth. He is not what he appeared to be. He has not appeared to be anything for a very long time.'},
    'darek_shadow_bound': {'name': 'Darek Shadow-Bound', 'hp': 75, 'attack': 10, 'defense': 9, 'xp': 600, 'gil': 350, 'tier': 'boss', 'desc': 'A legendary vault infiltrator and master thief of the Iron Magpies clad in muffled midnight silk, armed with poisoned stilettos and bulging sacks of stolen Gil.'},
    'garrett_vault_creeper': {'name': 'Garrett the Vault-Creeper', 'hp': 75, 'attack': 10, 'defense': 9, 'xp': 600, 'gil': 350, 'tier': 'boss', 'desc': 'A wiry, ceiling-crawling lockpicker from the Iron Magpies, draped in dark oilskin and bristling with skeleton keys and smoke bombs.'},
    'felix_ghost_hand': {'name': 'Felix "Ghost-Hand" Pryce', 'hp': 75, 'attack': 10, 'defense': 9, 'xp': 600, 'gil': 350, 'tier': 'boss', 'desc': 'The infamous phantom cutpurse of the Iron Magpies, moving soundlessly through vault shadows with enchanted picks and twin concealed daggers.'},
    'whisperwood_heart': {'name': 'Heart of the Whisperwood', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 1200, 'gil': 0, 'tier': 'boss', 'desc': 'The Whisperwood is not a forest. It is one organism. This is its center. This is what swallowed Aeridor.'},
    'elara_turned': {'name': 'Elder Elara (Turned)', 'hp': 70, 'attack': 12, 'defense': 12, 'xp': 950, 'gil': 0, 'tier': 'boss', 'desc': "Something has been inside her for a long time. The weight she carries. The warnings she wouldn't give. Now you know why."},
    'strahd_lord_of_shadows': {'undead': True, 'name': 'Strahd, Lord of Shadows', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 4500, 'gil': 500, 'tier': 'boss', 'desc': 'A vampire lord older than Oakhaven itself. He ruled a kingdom once. Now he rules only the dark. His sword arm has not dulled in centuries.'},
    'lolth_emissary': {'name': "Lolth's Emissary", 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 4000, 'gil': 400, 'tier': 'boss', 'desc': 'An avatar of the Spider Queen, draped in living silk. Eight eyes regard you from beneath a crown of chitin. The webs here are older than the trees.'},
    'the_dracolich': {'name': 'The Dracolich', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 7500, 'gil': 600, 'tier': 'boss', 'desc': 'A dragon that chose undeath over oblivion. Its bones are fused with Aeridorian crystal. Its breath is necrotic frost. It remembers everything.'},
    'elder_brain': {'name': 'The Elder Brain', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 3500, 'gil': 300, 'tier': 'boss', 'desc': 'The collective consciousness of an illithid colony, pulsing in a pool of brine beneath the ruins. It has been thinking about you for a very long time.'},
    'rakthar_pit_lord': {'name': "Rak'thar, Pit Lord", 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 6500, 'gil': 0, 'tier': 'boss', 'desc': 'An archdevil summoned through an Aeridorian gate that was never meant to open. He is patient, armored in contract-forged iron, and he has already taken your measure.'},
    'beholder_king': {'name': 'The Beholder King', 'hp': 95, 'attack': 12, 'defense': 12, 'xp': 3000, 'gil': 350, 'tier': 'boss', 'desc': 'A floating sphere of hate with a central eye that unmakes magic and a crown of stalks that each carry death in a different flavor. It believes it is the only real thing in the room.'},
    'ashardalon_echo': {'name': "Ashardalon's Echo", 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 9000, 'gil': 800, 'tier': 'boss', 'desc': 'The resonant memory of an ancient wyrm, crystallized in Aeridorian stone. It is not alive. It does not need to be. Its fire is real enough.'},
    'aboleth_dreamer': {'name': 'The Aboleth Dreamer', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 3000, 'gil': 250, 'tier': 'boss', 'desc': 'An aquatic horror from before the age of mortals. It sleeps beneath the deepest ruins and dreams of a time when it ruled everything. Its dreams are contagious.'},
    'bone_colossus': {'undead': True, 'name': 'The Bone Colossus', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 5000, 'gil': 0, 'tier': 'boss', 'desc': 'An undead construct assembled from the remains of a thousand soldiers. It stands three stories tall and its fists are siege weapons. The Whisperwood built it from what it swallowed.'},
    'malachar_the_undying': {'name': 'Malachar the Undying', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 5500, 'gil': 600, 'tier': 'boss', 'desc': "Aethelgard's last archmage. He did not die when Aeridor fell — he refused. His phylactery is somewhere in the ruins, and he has had centuries to prepare for visitors."},
    'whisperwood_titan': {'name': 'The Whisperwood Titan', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 4000, 'gil': 0, 'tier': 'boss', 'desc': 'A colossus of root and stone that stirs when the forest is deeply threatened. It moves like an earthquake and speaks in the groaning of a thousand trees bending at once.'},
    'vorath_chain_devil': {'name': 'Vorath, the Chain Devil', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 4500, 'gil': 400, 'tier': 'boss', 'desc': 'A devil that binds souls with chains forged from broken promises. Each link was a person once. He offers deals in a voice like dragging iron across stone.'},
    'tunnel_crawler': {'name': 'Tunnel Crawler', 'hp': 73, 'attack': 7, 'defense': 9, 'xp': 400, 'gil': 100, 'tier': 'hard', 'desc': 'A blind, pale centipede the size of a warhorse. It navigates by tasting the vibrations of your footsteps.'},
    'abandoned_miner_ghoul': {'name': 'Abandoned Miner Ghoul', 'hp': 87, 'attack': 7, 'defense': 9, 'xp': 450, 'gil': 120, 'tier': 'hard', 'desc': 'It still wears the Ironclad Guild tabard, though it is soaked in centuries of grime. Its pickaxe is fused to its hand.'},
    'cave_troll': {'name': 'Cave Troll', 'hp': 55, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 150, 'tier': 'deadly', 'desc': 'A hulking mass of muscle and fungus. It regenerates in the dark and hates the light of your lantern.'},
    'the_first_miner': {'name': 'The First Miner', 'hp': 87, 'attack': 12, 'defense': 12, 'xp': 1500, 'gil': 400, 'tier': 'boss', 'desc': 'He struck the first stone when the mine was opened. He never left. His eyes are solid white crystals.'},
    'bone_weaver_spider': {'name': 'Bone Weaver Spider', 'hp': 50, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 150, 'tier': 'deadly', 'desc': 'It uses femurs and ribcages to anchor its webs. The silk is as hard as steel wire.'},
    'crypt_stalker': {'undead': True, 'name': 'Crypt Stalker', 'hp': 45, 'attack': 10, 'defense': 10, 'xp': 550, 'gil': 180, 'tier': 'deadly', 'desc': 'A four-legged undead horror that runs silently along the ceiling, waiting to drop on unsuspecting delvers.'},
    'ossuary_golem': {'name': 'Ossuary Golem', 'hp': 70, 'attack': 10, 'defense': 10, 'xp': 800, 'gil': 200, 'tier': 'deadly', 'desc': 'A construct built entirely from skulls and mortared with dried blood. It moans with a hundred voices when struck.'},
    'the_unburied_king': {'name': 'The Unburied King', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 2500, 'gil': 600, 'tier': 'boss', 'desc': 'He ruled these catacombs before the mountain was ever mined. He sits on a throne of spinal cords, wielding a femur like a scepter.'},
    'forge_fire_elemental': {'name': 'Forge Fire Elemental', 'hp': 60, 'attack': 10, 'defense': 10, 'xp': 750, 'gil': 200, 'tier': 'deadly', 'desc': 'A living pillar of white-hot plasma that escaped the ancient furnaces. The air blisters your skin just standing near it.'},
    'slag_horror': {'name': 'Slag Horror', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 850, 'gil': 220, 'tier': 'deadly', 'desc': 'A gelatinous mass of molten metal and discarded impurities. It burns through armor and flesh with equal ease.'},
    'iron_sentinel': {'name': 'Iron Sentinel', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1000, 'gil': 300, 'tier': 'deadly', 'desc': 'A towering construct of dark iron, programmed a thousand years ago to protect the forge from intruders. It still remembers its orders.'},
    'the_living_forge': {'name': 'The Living Forge', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 4000, 'gil': 1000, 'tier': 'boss', 'desc': 'The forge itself came alive, its bellows breathing and its hammers swinging on their own. It wants to reforge you into a sword.'},
    'void_stalker': {'name': 'Void Stalker', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1200, 'gil': 300, 'tier': 'deadly', 'desc': 'A creature from the space between stars. It slips through the dark like smoke, its claws tearing reality itself.'},
    'abyssal_crawler': {'name': 'Abyssal Crawler', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1400, 'gil': 350, 'tier': 'deadly', 'desc': 'An armored behemoth adapted to the crushing pressure of the deep dark. Its shell is nearly impenetrable.'},
    'mind_flayer_outcast': {'name': 'Mind Flayer Outcast', 'hp': 70, 'attack': 10, 'defense': 10, 'xp': 1500, 'gil': 400, 'tier': 'deadly', 'desc': 'An illithid severed from the Elder Brain, wandering the deep alone. Its psychic blasts are fueled by pure desperation.'},
    'the_deep_watcher': {'name': 'The Deep Watcher', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 6000, 'gil': 1500, 'tier': 'boss', 'desc': 'A massive, unblinking eye floating in the center of the void. To look directly at it is to invite madness into your mind.'},
    'crystal_golem': {'name': 'Crystal Golem', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 2000, 'gil': 500, 'tier': 'deadly', 'desc': 'Constructed from pure Aeridorian resonance crystals. Its strikes vibrate with a frequency that shatters bone instantly.'},
    'resonance_wraith': {'undead': True, 'name': 'Resonance Wraith', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 2200, 'gil': 550, 'tier': 'deadly', 'desc': "An ethereal entity formed from the mountain's ambient magical energy. It phases through attacks and sings a song of destruction."},
    'core_guardian': {'name': 'Core Guardian', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 2500, 'gil': 600, 'tier': 'deadly', 'desc': "A flawless, monolithic entity stationed just above the mountain's heart. Its armor is seamless, its weapons are absolute."},
    'the_mountain_heart': {'name': 'The Mountain Heart', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 15000, 'gil': 5000, 'tier': 'boss', 'desc': 'The sentient core of the Spine of the World. It does not speak, it does not move. It simply erases those who dare to approach it.'},
    'pit_viper': {'name': 'Pit Viper', 'hp': 35, 'attack': 5, 'defense': 8, 'xp': 30, 'gil': 8, 'tier': 'easy', 'desc': 'A venomous serpent that nests in collapsed shafts. Its heat pits detect warm-blooded prey in total darkness.'},
    'rubble_golem': {'name': 'Rubble Golem', 'hp': 90, 'attack': 7, 'defense': 12, 'xp': 55, 'gil': 18, 'tier': 'medium', 'desc': 'Loose stones animated by residual Aeridorian energy. It reassembles itself from the walls when disturbed.'},
    'gas_spore': {'name': 'Gas Spore', 'hp': 25, 'attack': 5, 'defense': 8, 'xp': 40, 'gil': 12, 'tier': 'easy', 'desc': "A floating fungal sphere that detonates on contact. The miners called them 'pocket deaths.'"},
    'ore_mimic': {'name': 'Ore Mimic', 'hp': 75, 'attack': 7, 'defense': 10, 'xp': 65, 'gil': 30, 'tier': 'medium', 'desc': 'It looks exactly like a vein of precious ore until you swing your pickaxe. Then it swings back.'},
    'tunnel_wyrm': {'name': 'Tunnel Wyrm', 'hp': 100, 'attack': 7, 'defense': 9, 'xp': 75, 'gil': 22, 'tier': 'medium', 'desc': 'A juvenile drake that burrowed too deep and adapted. Eyeless, earless, and entirely guided by tremorsense.'},
    'bone_amalgam': {'undead': True, 'name': 'Bone Amalgam', 'hp': 100, 'attack': 7, 'defense': 12, 'xp': 85, 'gil': 28, 'tier': 'medium', 'desc': 'Dozens of skeletons fused into a single shambling mass. It has too many arms and not enough coordination, but sheer volume compensates.'},
    'corpse_lantern': {'undead': True, 'name': 'Corpse Lantern', 'hp': 29, 'attack': 7, 'defense': 9, 'xp': 90, 'gil': 25, 'tier': 'hard', 'desc': 'A floating skull wreathed in sickly green flame. It lures the unwary deeper into the warrens with its hypnotic glow.'},
    'charnel_crawler': {'name': 'Charnel Crawler', 'hp': 49, 'attack': 7, 'defense': 9, 'xp': 95, 'gil': 30, 'tier': 'hard', 'desc': 'A centipede-like horror that feeds on grave dust and calcified marrow. Its mandibles secrete a paralytic toxin.'},
    'burial_mimic': {'name': 'Burial Mimic', 'hp': 68, 'attack': 7, 'defense': 9, 'xp': 100, 'gil': 35, 'tier': 'hard', 'desc': 'It disguises itself as a sarcophagus. When you open the lid, the lid opens you.'},
    'cairn_wight': {'name': 'Cairn Wight', 'hp': 53, 'attack': 7, 'defense': 9, 'xp': 110, 'gil': 32, 'tier': 'hard', 'desc': 'An ancient warrior entombed standing upright. It draws its sword with the practiced ease of someone who has been rehearsing for centuries.'},
    'crucible_ooze': {'name': 'Crucible Ooze', 'hp': 63, 'attack': 7, 'defense': 9, 'xp': 120, 'gil': 30, 'tier': 'hard', 'desc': 'Molten metal waste that achieved a rudimentary sentience. It absorbs weapons and grows stronger with each meal.'},
    'bellows_construct': {'name': 'Bellows Construct', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 140, 'gil': 40, 'tier': 'hard', 'desc': 'An Aeridorian maintenance unit with oversized pneumatic arms. Its pressure valves scream when it charges.'},
    'anvil_golem': {'name': 'Anvil Golem', 'hp': 45, 'attack': 10, 'defense': 10, 'xp': 160, 'gil': 45, 'tier': 'deadly', 'desc': 'Built from a single massive anvil and animated by forge-magic. Every step shakes the floor. Every fist reshapes the architecture.'},
    'chain_horror': {'name': 'Chain Horror', 'hp': 30, 'attack': 10, 'defense': 10, 'xp': 150, 'gil': 38, 'tier': 'deadly', 'desc': "Animated chains from the forge's hoisting apparatus. They lash out with razor links and drag victims into the machinery."},
    'furnace_wight': {'name': 'Furnace Wight', 'hp': 37, 'attack': 10, 'defense': 10, 'xp': 170, 'gil': 42, 'tier': 'deadly', 'desc': 'A forge worker who died at their station. The furnace heat preserved the body perfectly. The resentment preserved the soul.'},
    'void_lamprey': {'name': 'Void Lamprey', 'hp': 68, 'attack': 7, 'defense': 9, 'xp': 210, 'gil': 55, 'tier': 'hard', 'desc': 'An eel-like creature that swims through the spaces between dimensions. Its bite leaves wounds that never fully close.'},
    'psychic_leech': {'name': 'Psychic Leech', 'hp': 30, 'attack': 10, 'defense': 10, 'xp': 250, 'gil': 60, 'tier': 'deadly', 'desc': 'A brain-shaped parasite that feeds on conscious thought. Proximity causes nosebleeds and fragmented memories.'},
    'null_wraith': {'undead': True, 'name': 'Null Wraith', 'hp': 40, 'attack': 10, 'defense': 10, 'xp': 230, 'gil': 58, 'tier': 'deadly', 'desc': 'The ghost of something that was never alive. It exists as an absence — a hole in reality that moves with deliberate malice.'},
    'thought_eater': {'name': 'Thought Eater', 'hp': 32, 'attack': 10, 'defense': 10, 'xp': 240, 'gil': 62, 'tier': 'deadly', 'desc': 'An ethereal predator that consumes ideas. Survivors of its attacks describe a permanent, specific gap in their knowledge.'},
    'depth_crawler': {'name': 'Depth Crawler', 'hp': 47, 'attack': 10, 'defense': 10, 'xp': 260, 'gil': 65, 'tier': 'deadly', 'desc': 'An armored arthropod the size of a horse, adapted to crushing pressure. It clicks its mandibles in a pattern that sounds like counting.'},
    'resonance_golem': {'name': 'Resonance Golem', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 550, 'gil': 140, 'tier': 'deadly', 'desc': 'A towering construct of pure crystallized resonance. It hums at a frequency that liquefies unprotected organs.'},
    'vessel_husk': {'name': 'Vessel Husk', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 150, 'tier': 'deadly', 'desc': 'The dried remains of a previous Resonance Vessel. Elara was not the first. This one still remembers its purpose.'},
    'core_parasite': {'name': 'Core Parasite', 'hp': 62, 'attack': 10, 'defense': 10, 'xp': 650, 'gil': 160, 'tier': 'deadly', 'desc': "A worm-like entity that burrows through the mountain's nervous system. It is both tumor and antibody."},
    'mountain_nerve': {'name': 'Mountain Nerve', 'hp': 50, 'attack': 10, 'defense': 10, 'xp': 500, 'gil': 130, 'tier': 'deadly', 'desc': "A tendril of the mountain's living infrastructure, severed and hostile. It lashes out with bioelectric pulses."},
    'tithe_collector': {'name': 'Tithe Collector', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 700, 'gil': 180, 'tier': 'deadly', 'desc': "An Aeridorian construct tasked with gathering organic material for the mountain's core. It considers you an overdue payment."},
    'blind_cave_leech': {'name': 'Blind Cave Leech', 'hp': 45, 'attack': 5, 'defense': 8, 'xp': 35, 'gil': 10, 'tier': 'easy', 'desc': 'It drops from the cavern ceiling without a sound, seeking the warmth of blood. It has no eyes, only hunger.'},
    'rust_lung_miner': {'name': 'Rust-Lung Miner', 'hp': 50, 'attack': 5, 'defense': 8, 'xp': 45, 'gil': 12, 'tier': 'easy', 'desc': 'A former worker of the deep tunnels. Its lungs gave out years ago, replaced by a wet, rattling cough and an endless hostility toward the living.'},
    'chittering_skitterer': {'name': 'Chittering Skitterer', 'hp': 30, 'attack': 5, 'defense': 8, 'xp': 30, 'gil': 8, 'tier': 'easy', 'desc': 'A multi-legged vermin with a hard carapace. It moves erratically, always attempting to flank its prey in the dark.'},
    'iron_blight_bat': {'name': 'Iron-Blight Bat', 'hp': 40, 'attack': 7, 'defense': 9, 'xp': 40, 'gil': 15, 'tier': 'medium', 'desc': 'Oversized and mutated by the ores of the mountain. Its bite leaves behind jagged flakes of toxic rust.'},
    'subterranean_prowler': {'name': 'Subterranean Prowler', 'hp': 85, 'attack': 7, 'defense': 9, 'xp': 60, 'gil': 20, 'tier': 'medium', 'desc': 'A sleek, pale predator adapted to complete darkness. It tracks prey by the vibrations of their heartbeat.'},
    'foremans_enforcer': {'name': "Foreman's Enforcer", 'hp': 100, 'attack': 7, 'defense': 10, 'xp': 80, 'gil': 25, 'tier': 'medium', 'desc': 'Once tasked with keeping the miners in line, now tasked with keeping intruders out. It wields a massive, blood-stained pickaxe.'},
    'marrow_hound': {'undead': True, 'name': 'Marrow Hound', 'hp': 70, 'attack': 7, 'defense': 9, 'xp': 50, 'gil': 15, 'tier': 'medium', 'desc': "A feral canine assembled from mismatched bones. It doesn't bark; it only clatters as it charges."},
    'crypt_warden': {'name': 'Crypt Warden', 'hp': 100, 'attack': 7, 'defense': 12, 'xp': 90, 'gil': 30, 'tier': 'medium', 'desc': 'A skeletal guardian adorned in rusted armor. Its eye sockets burn with a pale, cold flame.'},
    'whispering_skull_swarm': {'name': 'Whispering Skull-Swarm', 'hp': 39, 'attack': 7, 'defense': 9, 'xp': 70, 'gil': 20, 'tier': 'hard', 'desc': 'A dozen animated skulls orbiting each other, chattering incessantly. The noise is disorienting and maddening.'},
    'ash_wraith': {'undead': True, 'name': 'Ash Wraith', 'hp': 43, 'attack': 7, 'defense': 9, 'xp': 100, 'gil': 25, 'tier': 'hard', 'desc': 'The bitter remains of a cremated soul. It phases through solid bone, leaving a trail of choking grey dust.'},
    'ossified_terror': {'name': 'Ossified Terror', 'hp': 73, 'attack': 7, 'defense': 9, 'xp': 120, 'gil': 35, 'tier': 'hard', 'desc': 'A hulking amalgamation of ribcages and femurs woven together by dark magic. It crushes everything in its path.'},
    'entombed_scholar': {'undead': True, 'name': 'Entombed Scholar', 'hp': 30, 'attack': 10, 'defense': 10, 'xp': 150, 'gil': 40, 'tier': 'deadly', 'desc': 'It studied the dark resonance of these catacombs until it became part of them. It casts spells of pure, focused despair.'},
    'slag_crawler_spine': {'name': 'Slag-Crawler', 'hp': 49, 'attack': 7, 'defense': 9, 'xp': 110, 'gil': 25, 'tier': 'hard', 'desc': 'A crustacean-like entity with a shell made of hardened slag. It spits globs of superheated metal.'},
    'ignited_sentinel': {'name': 'Ignited Sentinel', 'hp': 68, 'attack': 7, 'defense': 9, 'xp': 140, 'gil': 35, 'tier': 'hard', 'desc': 'An Aeridorian construct permanently set on fire. The heat radiating from it warps the air and scorches the ground.'},
    'smoldering_ash_walker': {'name': 'Smoldering Ash-Walker', 'hp': 58, 'attack': 7, 'defense': 9, 'xp': 130, 'gil': 30, 'tier': 'hard', 'desc': 'A humanoid figure composed entirely of burning embers. Its footsteps leave permanent scorch marks.'},
    'molten_slime': {'name': 'Molten Slime', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 150, 'gil': 40, 'tier': 'hard', 'desc': 'A blob of liquid fire that absorbed industrial runoff. Touching it is a very bad idea.'},
    'brass_plated_hound': {'name': 'Brass-Plated Hound', 'hp': 32, 'attack': 10, 'defense': 10, 'xp': 160, 'gil': 45, 'tier': 'deadly', 'desc': 'A mechanical beast driven by an internal furnace. It vents steam when angry, which is always.'},
    'forge_fire_wisp': {'name': 'Forge-Fire Wisp', 'hp': 30, 'attack': 10, 'defense': 10, 'xp': 180, 'gil': 50, 'tier': 'deadly', 'desc': 'A concentrated spark of Aeridorian forge-magic. Extremely fragile, but capable of incinerating a heavily armored knight.'},
    'void_touched_weaver': {'name': 'Void-Touched Weaver', 'hp': 73, 'attack': 7, 'defense': 9, 'xp': 200, 'gil': 55, 'tier': 'hard', 'desc': "A massive arachnid corrupted by the deep resonance. Its webs don't just trap the body; they trap the mind."},
    'deep_stalker': {'name': 'Deep Stalker', 'hp': 87, 'attack': 7, 'defense': 9, 'xp': 220, 'gil': 60, 'tier': 'hard', 'desc': "Tall, gangly, and utterly silent. You only know it's there when you feel its cold breath on your neck."},
    'abyssal_leech_spine': {'name': 'Abyssal Leech', 'hp': 58, 'attack': 7, 'defense': 9, 'xp': 190, 'gil': 50, 'tier': 'hard', 'desc': 'A monstrous annelid that thrives in the absolute dark. Its bite drains both blood and magical energy.'},
    'eyeless_horror': {'name': 'Eyeless Horror', 'hp': 50, 'attack': 10, 'defense': 10, 'xp': 300, 'gil': 75, 'tier': 'deadly', 'desc': 'A hulking mass of flesh and teeth. It relies entirely on echolocation, shrieking constantly to map its surroundings.'},
    'resonance_warped_troll': {'name': 'Resonance-Warped Troll', 'hp': 62, 'attack': 10, 'defense': 10, 'xp': 350, 'gil': 80, 'tier': 'deadly', 'desc': 'A cave troll that wandered too deep. Crystals jut from its skin, granting it terrible magical resistance but driving it insane.'},
    'the_lurking_shadow': {'name': 'The Lurking Shadow', 'hp': 42, 'attack': 10, 'defense': 10, 'xp': 400, 'gil': 100, 'tier': 'deadly', 'desc': 'A predator made of pure darkness. It snuffs out torches merely by existing near them.'},
    'pulse_walker': {'name': 'Pulse-Walker', 'hp': 55, 'attack': 10, 'defense': 10, 'xp': 500, 'gil': 120, 'tier': 'deadly', 'desc': 'An entity animated by the heartbeat of the mountain. Its attacks strike in perfect rhythm with the pulsing walls.'},
    'crystalline_abomination': {'name': 'Crystalline Abomination', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 600, 'gil': 150, 'tier': 'deadly', 'desc': 'A jagged horror of pure resonance crystal. It shatters weapons that strike it and hums with a deafening frequency.'},
    'flesh_forged_construct': {'name': 'Flesh-Forged Construct', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 750, 'gil': 200, 'tier': 'deadly', 'desc': "Aeridorian machinery fused with organic matter. The horrible culmination of the mountain's long digestion."},
    'the_mountains_white_blood': {'name': "The Mountain's White Blood", 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 900, 'gil': 250, 'tier': 'deadly', 'desc': "A massive, rolling wave of corrosive white fluid that functions as the mountain's immune response."},
    'aeridorian_echo': {'undead': True, 'name': 'Aeridorian Echo', 'hp': 70, 'attack': 10, 'defense': 10, 'xp': 850, 'gil': 220, 'tier': 'deadly', 'desc': 'A ghostly projection of a long-dead Aeridorian geomancer. It wields ancient, forgotten magic with perfect precision.'},
    'core_warped_behemoth': {'name': 'Core-Warped Behemoth', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1200, 'gil': 300, 'tier': 'deadly', 'desc': "A legendary beast entirely consumed and puppeteered by the mountain's core. Its eyes are empty white crystals."},
    'black_dragon': {'name': 'Black Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 650, 'gil': 350, 'tier': 'deadly', 'desc': 'Acid breath. Nests in places of long decay. The Bone Warrens suit it perfectly. Its scales have the flat darkness of things that have never seen sun.'},
    'blue_dragon': {'name': 'Blue Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 660, 'gil': 360, 'tier': 'deadly', 'desc': 'Lightning breath drawn to the resonance conducting through ancient bone. It found the Warrens and decided to stay. The lightning has been doing interesting things to the carvings.'},
    'green_dragon': {'name': 'Green Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 655, 'gil': 355, 'tier': 'deadly', 'desc': 'Poison breath. Coils through the burial alcoves. The poison has preserved some things that would otherwise have rotted. It considers this an artistic contribution.'},
    'white_dragon': {'name': 'White Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 640, 'gil': 340, 'tier': 'deadly', 'desc': 'Cold breath. The least intelligent of the chromatics, but cold this far underground serves a different purpose than on a mountaintop. The Warrens have a cryogenic quality to them now.'},
    'ancient_black_dragon': {'name': 'Ancient Black Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 900, 'gil': 600, 'tier': 'deadly', 'desc': "Old enough that its acid has eaten through the Forge's original stonework. The Guild stumbled onto its territory and didn't understand why the walls were dissolving."},
    'ancient_blue_dragon': {'name': 'Ancient Blue Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 920, 'gil': 620, 'tier': 'deadly', 'desc': "Its lightning storms precede it by two floors. The Aeridorian equipment here hasn't been properly grounded in six centuries. This was not a problem until recently."},
    'ancient_green_dragon': {'name': 'Ancient Green Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 910, 'gil': 610, 'tier': 'deadly', 'desc': 'Its poison has achieved a biological complexity that the Aeridorian alchemists would have studied with great interest. They are not available for comment.'},
    'ancient_white_dragon': {'name': 'Ancient White Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 890, 'gil': 580, 'tier': 'deadly', 'desc': "Ancient and cold and patient. The forge zone's warmth ends at its floor. Below it, everything is ice-rimed. Above it, the forge's heat reasserts. The boundary is exact."},
    'gold_dragon': {'name': 'Gold Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 750, 'gil': 500, 'tier': 'deadly', 'desc': "Hoarding the Forge's unclaimed output. It has been down here since before the Guild, accumulating Aeridorian alloys it cannot use and does not understand. It will not share."},
    'silver_dragon': {'name': 'Silver Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 720, 'gil': 480, 'tier': 'deadly', 'desc': 'Assigned by Aeridor to guard the forge approaches. The assignment is 600 years overdue for review. It is still doing it. Duty, in its estimation, does not expire.'},
    'bronze_dragon': {'name': 'Bronze Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 740, 'gil': 490, 'tier': 'deadly', 'desc': "The oldest of the forge's metallic guardians. Its breath carries repulsion-force derived from old storm-binding. It was here before the forge. It is not clear what it was guarding before."},
    'copper_dragon': {'name': 'Copper Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 710, 'gil': 470, 'tier': 'deadly', 'desc': 'The most unpredictable. Its acid-breath slows targets and it will absolutely attempt to negotiate mid-combat. The negotiation is not in good faith. The acid is.'},
    'brass_dragon': {'name': 'Brass Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 700, 'gil': 460, 'tier': 'deadly', 'desc': "Genuinely wants to talk. Its sleep-breath fires first because conversation is easier when the other party isn't moving. If you defeat it, it is mostly just disappointed."},
    'ancient_gold_dragon': {'name': 'Ancient Gold Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 1000, 'gil': 800, 'tier': 'deadly', 'desc': "Hoards knowledge in the Deep Dark, not treasure. It knows what is at the bottom. It will not tell you. If you ask it why, it says: because it won't help."},
    'ancient_silver_dragon': {'name': 'Ancient Silver Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 980, 'gil': 780, 'tier': 'deadly', 'desc': 'Its cold breath can freeze entire corridors in the Deep Dark. It is down here because the surface became intolerable. It has not specified why. Its eyes are very tired.'},
    'storm_dragon': {'name': 'Storm Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 700, 'gil': 400, 'tier': 'deadly', 'desc': "Native to the Spine's upper peaks. Driven inward by whatever is below floor 46. It does not know what drove it. It knows it was afraid. Storm dragons are not afraid of things."},
    'shadow_dragon': {'name': 'Shadow Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 690, 'gil': 380, 'tier': 'deadly', 'desc': 'Lives in the space between forge-fires. Necrotic breath. It is not shadow-colored — it is shadow-shaped. The difference matters when you try to hit it.'},
    'crystal_dragon': {'name': 'Crystal Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 720, 'gil': 420, 'tier': 'deadly', 'desc': "Aeridorian-made. Breathes resonance rather than fire. Its scales refract light incorrectly. Elara has one note in her journal about crystal dragons and it just says 'no.'"},
    'void_dragon': {'name': 'Void Dragon', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 760, 'gil': 0, 'tier': 'deadly', 'desc': 'No breath weapon. No element. It nullifies. Magic fails near it. Equipment stops functioning correctly. Reality in its immediate vicinity is a suggestion rather than a constraint.'},
    'aeridor_wyrm': {'name': 'Aeridor Wyrm', 'hp': 75, 'attack': 10, 'defense': 10, 'xp': 780, 'gil': 450, 'tier': 'deadly', 'desc': 'Not exactly a dragon. A dragon-shaped resonance entity native to the depths. The Aeridorian archives classified it as infrastructure. The archives were wrong, but only slightly.'},
    'foreman_kregg': {'name': 'Foreman Kregg', 'hp': 70, 'attack': 12, 'defense': 12, 'xp': 600, 'gil': 200, 'tier': 'boss', 'desc': "The Ironclad Guild's enforcer in the deep tunnels. Doesn't ask questions. Follows Valdric's orders. A pickaxe in one hand, a weighted chain in the other."},
    'the_unburied': {'undead': True, 'name': 'The Unburied', 'hp': 87, 'attack': 12, 'defense': 12, 'xp': 800, 'gil': 250, 'tier': 'boss', 'desc': "A miner who died in the abandoned section and didn't stay dead. The Guild lantern still clips to his belt. He remembers the way out. He can never leave."},
    'resonance_warden': {'name': 'Resonance Warden', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 1000, 'gil': 350, 'tier': 'boss', 'desc': 'An Aeridorian construct of pure crystal. Built to protect the resonance vein. It has been doing so for a thousand years. It is very good at its job.'},
    'the_last_of_the_party': {'name': 'The Last of the Party', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 1200, 'gil': 400, 'tier': 'boss', 'desc': "He was the mining party's leader. He found what was sealed. He wasn't strong enough to resist it. His pickaxe is still in his hand. His eyes are not his own."},
    'the_bound_architect': {'name': 'The Bound Architect', 'hp': 100, 'attack': 12, 'defense': 12, 'xp': 2000, 'gil': 600, 'tier': 'boss', 'desc': 'The thing that built the deep vault. Still here. Still building. It is not Aeridorian — it is what the Aeridorians found and tried to contain. It has been patient. It is finished waiting.'},
    'wood_spider': {'name': 'Wood Spider', 'hp': 12, 'attack': 2, 'defense': 9, 'xp': 18, 'gil': 4, 'tier': 'trivial', 'desc': 'A small, hairy forest arachnid that drops from branches.'},
    'decayed_shambler': {'name': 'Decayed Shambler', 'hp': 15, 'attack': 2, 'defense': 8, 'xp': 20, 'gil': 5, 'tier': 'trivial', 'desc': 'A minor pile of animate leaves and rotting twigs.'},
    'whisperwood_crayfish': {'name': 'Whisperwood Crayfish', 'hp': 25, 'attack': 3, 'defense': 9, 'xp': 45, 'gil': 12, 'tier': 'easy', 'desc': 'An aggressive, armored crustacean guarding shallow pools.'},
    'forest_adder': {'name': 'Forest Adder', 'hp': 28, 'attack': 4, 'defense': 10, 'xp': 50, 'gil': 15, 'tier': 'easy', 'desc': 'A venomous snake camouflaged in the undergrowth.'},
    'briar_slime': {'name': 'Briar Slime', 'hp': 32, 'attack': 3, 'defense': 8, 'xp': 55, 'gil': 18, 'tier': 'easy', 'desc': 'A green ooze studded with sharp thorns.'},
    'canopy_leaper': {'name': 'Canopy Leaper', 'hp': 22, 'attack': 4, 'defense': 10, 'xp': 48, 'gil': 14, 'tier': 'easy', 'desc': 'A small, highly athletic mammal that pounces from above.'},
    'trade_road_highwayman': {'name': 'Highwayman', 'hp': 65, 'attack': 5, 'defense': 11, 'xp': 90, 'gil': 35, 'tier': 'medium', 'desc': 'A desperate cutthroat shaking down merchants on the Trade Road.'},
    'mossy_troll': {'name': 'Mossy Troll', 'hp': 95, 'attack': 6, 'defense': 10, 'xp': 130, 'gil': 45, 'tier': 'medium', 'desc': 'A lumbering beast covered in thick moss and lichen.'},
    'shadow_wisp': {'name': 'Shadow Wisp', 'hp': 50, 'attack': 6, 'defense': 12, 'xp': 110, 'gil': 30, 'tier': 'medium', 'desc': 'A pulsing orb of dark energy that drains warmth.'},
    'ruin_crawler': {'name': 'Ruin Crawler', 'hp': 70, 'attack': 5, 'defense': 11, 'xp': 100, 'gil': 40, 'tier': 'medium', 'desc': 'A centipede-like scavenger nesting in Aeridorian rubble.'},
    'stone_construct': {'name': 'Stone Construct', 'hp': 85, 'attack': 5, 'defense': 12, 'xp': 120, 'gil': 50, 'tier': 'medium', 'desc': 'A small guardian made of granite, animated by ancient magic.'},
    'mud_golem': {'name': 'Mud Golem', 'hp': 90, 'attack': 5, 'defense': 9, 'xp': 115, 'gil': 38, 'tier': 'medium', 'desc': 'A shifting pile of wet earth and clay.'},
    'cave_bear': {'name': 'Cave Bear', 'hp': 78, 'attack': 7, 'defense': 9, 'xp': 250, 'gil': 80, 'tier': 'hard', 'desc': 'A massive, scarred bear nesting in subterranean caverns.'},
    'aeridorian_sentinel': {'name': 'Aeridorian Sentinel', 'hp': 68, 'attack': 7, 'defense': 9, 'xp': 280, 'gil': 100, 'tier': 'hard', 'desc': 'An ancient bronze automation patrolling the ruins.'},
    'whispering_shade': {'undead': True, 'name': 'Whispering Shade', 'hp': 53, 'attack': 7, 'defense': 9, 'xp': 260, 'gil': 90, 'tier': 'hard', 'desc': 'A lingering soul that feeds on the sanity of travelers.'},
    'bog_hag': {'name': 'Bog Hag', 'hp': 63, 'attack': 7, 'defense': 9, 'xp': 240, 'gil': 85, 'tier': 'hard', 'desc': 'A wicked spellcaster dwelling in the swampy depths.'},
    'drake_hatchling': {'name': 'Drake Hatchling', 'hp': 73, 'attack': 7, 'defense': 9, 'xp': 300, 'gil': 110, 'tier': 'hard', 'desc': 'A small but fierce reptilian beast breathing embers.'},
    'ruin_gorgon': {'name': 'Ruin Gorgon', 'hp': 55, 'attack': 10, 'defense': 10, 'xp': 800, 'gil': 300, 'tier': 'deadly', 'desc': 'A petrifying monstrosity stalking the deepest Aeridorian chambers.'},
    'cave_hydra': {'name': 'Cave Hydra', 'hp': 65, 'attack': 10, 'defense': 10, 'xp': 950, 'gil': 350, 'tier': 'deadly', 'desc': 'A multi-headed reptilian horror that regenerates rapidly.'},
    'whisperwood_terror': {'name': 'Whisperwood Terror', 'hp': 60, 'attack': 10, 'defense': 10, 'xp': 900, 'gil': 320, 'tier': 'deadly', 'desc': 'A colossal, mutated plant creature with crushing vines.'},
    'void_stalker_prime': {'name': 'Void Stalker Prime', 'hp': 52, 'attack': 10, 'defense': 10, 'xp': 1100, 'gil': 400, 'tier': 'deadly', 'desc': 'An apex predator of the dark void, phasing between realities.'},
    'chimera': {'name': 'Chimera', 'hp': 62, 'attack': 10, 'defense': 10, 'xp': 1000, 'gil': 380, 'tier': 'deadly', 'desc': 'A horrific fusion of lion, goat, and serpent.'},
    'gorgon_queen': {'name': 'Gorgon Queen', 'hp': 95, 'attack': 12, 'defense': 12, 'xp': 3500, 'gil': 1500, 'tier': 'boss', 'desc': 'The legendary ruler of the ruins, whose gaze turns blood to stone.'},
    'ancient_behemoth': {'name': 'Ancient Behemoth', 'hp': 112, 'attack': 12, 'defense': 12, 'xp': 4500, 'gil': 2000, 'tier': 'boss', 'desc': 'A mythic beast of pure muscle and rage, sealed for centuries.'},
    'void_wraith_lord': {'undead': True, 'name': 'Void Wraith Lord', 'hp': 90, 'attack': 12, 'defense': 12, 'xp': 4000, 'gil': 1800, 'tier': 'boss', 'desc': 'A dark entity commanding the shadow hosts of the Deepwood.'},
    'titan_golem': {'name': 'Titan Golem', 'hp': 120, 'attack': 12, 'defense': 12, 'xp': 5000, 'gil': 2500, 'tier': 'boss', 'desc': 'A towering colossus of stone and steel defending the ancient core.'},
}



# ══════════════════════════════════════════════════════════
# Encounter Tables — what spawns where
# ══════════════════════════════════════════════════════════

ENCOUNTER_TABLES = {
    'whisperwood_edge': [('bat', 10), ('goblin', 8), ('goblin_guard', 6), ('flan', 6), ('mud_flan', 6), ('grat', 6), ('forest_boar', 6), ('leaf_bunny', 5), ('wisp', 5), ('nutkin', 5), ('myconid', 5), ('thorn_lizard', 5), ('snipper', 4), ('wolf', 3), ('microchu', 3), ('elf_toad', 3), ('kobold', 8), ('giant_rat_mtg', 7), ('slime', 7), ('stirge', 6), ('vegepygmy', 5), ('homunculus', 4), ('sahagin', 4), ('llanowar_scout', 3), ('mud_element', 3), ('skum', 3), ('fire_beetle', 5), ('large_bat', 4), ('gnoll_pup', 4), ('spiderling', 4), ('hornet', 3), ('imp', 3), ('leg_eater', 3), ('wererat', 3), ('decaying_skeleton', 3), ('black_flan', 4), ('blood_slime', 4), ('summer_hornet', 3), ('zombie', 3), ('black_goblin', 3), ('moth', 2), ('antler_stag', 2), ('giant_centipede', 2), ('wood_spider', 5), ('decayed_shambler', 5)],
    'whisperwood_deep': [('wolf', 14), ('werewolf', 12), ('ghoul', 12), ('ghost', 10), ('harpy', 8), ('wind_serpent', 7), ('treant', 5), ('owlbear', 8), ('bugbear', 7), ('displacer_beast', 6), ('gnoll_hunter', 6), ('manticore', 5), ('wyvern', 5), ('bulette', 4), ('malboro', 4), ('ettercap', 4), ('chimera_dd', 3), ('hook_horror', 3), ('umber_hulk', 3), ('grimlock', 3), ('troglodyte', 3), ('zu_ff', 2), ('coeurl', 6), ('basilisk', 5), ('bomb', 4), ('gnoll', 4), ('ogre', 3), ('stroper', 5), ('bloom_creeper', 5), ('pink_puff', 4), ('lamia', 4), ('dhorme_chimera', 3), ('abductor', 3), ('cray_claw', 3), ('mini_satana', 3), ('magic_pot', 2), ('reflect_mage', 2), ('alchemist', 2), ('jura_aevis', 2), ('archaeoaevis', 2), ('killer_mantis', 2), ('minotaur', 2), ('birostris', 2), ('veiled_stalker', 2), ('behemoth', 2), ('antlion', 2), ('griffon', 2), ('whisperwood_crayfish', 8), ('forest_adder', 8), ('briar_slime', 8), ('canopy_leaper', 8), ('mossy_troll', 6), ('whisperwood_terror', 4)],
    'trade_road': [('goblin', 25), ('goblin_guard', 15), ('bandit', 20), ('wolf', 12), ('cockatrice', 5), ('kobold', 12), ('mudbrawler', 10), ('xvart', 8), ('kenku', 7), ('lizardfolk_dd', 6), ('goblin_guide', 5), ('orc_pawn', 8), ('orc_centurion', 5), ('gnoll', 4), ('pugil', 3), ('sand_angler', 3), ('gigas', 5), ('lizardman', 4), ('sea_snake', 4), ('earth_bear', 3), ('trade_road_highwayman', 12), ('drake_hatchling', 6)],
    'aeridor_ruins': {'working_tunnels': [('tunnel_crawler', 15), ('abandoned_miner_ghoul', 15), ('cave_troll', 8), ('blind_cave_leech', 10), ('rust_lung_miner', 10), ('chittering_skitterer', 10), ('iron_blight_bat', 8), ('subterranean_prowler', 6), ('foremans_enforcer', 5), ('pit_viper', 10), ('rubble_golem', 6), ('gas_spore', 8), ('ore_mimic', 5), ('tunnel_wyrm', 5), ('mud_golem', 8), ('stone_construct', 8)], 'bone_warrens': [('bone_weaver_spider', 14), ('crypt_stalker', 14), ('ossuary_golem', 8), ('marrow_hound', 12), ('crypt_warden', 8), ('whispering_skull_swarm', 8), ('ash_wraith', 5), ('ossified_terror', 5), ('entombed_scholar', 4), ('bone_amalgam', 8), ('corpse_lantern', 5), ('charnel_crawler', 5), ('burial_mimic', 4), ('cairn_wight', 5), ('shadow_wisp', 8), ('whispering_shade', 6)], 'sunken_forge': [('forge_fire_elemental', 14), ('slag_horror', 14), ('iron_sentinel', 8), ('slag_crawler_spine', 8), ('ignited_sentinel', 8), ('smoldering_ash_walker', 8), ('molten_slime', 8), ('brass_plated_hound', 5), ('forge_fire_wisp', 4), ('crucible_ooze', 6), ('bellows_construct', 5), ('anvil_golem', 4), ('chain_horror', 4), ('furnace_wight', 4), ('ruin_crawler', 8)], 'deep_dark': [('void_stalker', 14), ('abyssal_crawler', 14), ('mind_flayer_outcast', 8), ('void_touched_weaver', 8), ('deep_stalker', 8), ('abyssal_leech_spine', 8), ('eyeless_horror', 6), ('resonance_warped_troll', 5), ('the_lurking_shadow', 4), ('void_lamprey', 6), ('psychic_leech', 4), ('null_wraith', 4), ('thought_eater', 4), ('depth_crawler', 5), ('cave_bear', 6), ('cave_hydra', 4)], 'heart_of_mountain': [('crystal_golem', 14), ('resonance_wraith', 14), ('core_guardian', 8), ('pulse_walker', 8), ('crystalline_abomination', 8), ('flesh_forged_construct', 6), ('the_mountains_white_blood', 6), ('aeridorian_echo', 5), ('core_warped_behemoth', 4), ('resonance_golem', 6), ('vessel_husk', 4), ('core_parasite', 4), ('mountain_nerve', 5), ('tithe_collector', 4), ('aeridorian_sentinel', 6), ('bog_hag', 6), ('ruin_gorgon', 4), ('void_stalker_prime', 4), ('chimera', 4)]},
}


# Apply baseline defense bumps to trivial and easy tiers dynamically
for _k, _v in MONSTERS.items():
    if _v.get("tier") == "trivial":
        _v["defense"] += 2
    elif _v.get("tier") == "easy":
        _v["defense"] += 1




# ══════════════════════════════════════════════════════════
# Helper functions
# ══════════════════════════════════════════════════════════

def get(name: str) -> dict | None:
    """
    Look up a monster by key. Case-insensitive with fuzzy fallback.
    Returns a deep copy (caller may mutate HP safely).
    """
    import copy
    # An empty name is contained in every monster's name, so the fuzzy
    # fallback handed back whichever monster came first.
    if not name or not str(name).strip():
        return None
    key = str(name).lower().strip().replace(" ", "_").replace("-", "_")

    # Exact match
    if key in MONSTERS:
        return copy.deepcopy(MONSTERS[key])

    # Partial match (unique)
    matches = [k for k in MONSTERS if key in k or k in key]
    if len(matches) == 1:
        return copy.deepcopy(MONSTERS[matches[0]])

    # Name field match
    name_str = str(name).lower()
    for k, v in MONSTERS.items():
        v_name = str(v.get("name", "")).lower()
        if name_str in v_name or v_name in name_str:
            return copy.deepcopy(MONSTERS[k])

    return None




def list_by_tier(tier: str) -> list[tuple[str, dict]]:
    """Return all monsters of a given tier."""
    return [(k, v) for k, v in MONSTERS.items() if v["tier"] == tier]


def format_bestiary() -> str:
    """Format full bestiary for Discord — paginated by tier."""
    tiers = ["trivial", "easy", "medium", "hard", "deadly", "boss"]
    lines = []
    for tier in tiers:
        monsters = list_by_tier(tier)
        if not monsters:
            continue
        lines.append(f"\n**── {tier.upper()} ──**")
        for key, m in sorted(monsters, key=lambda x: x[1]["hp"]):
            lines.append(
                f"`{key:<22}` {m['name']:<22} "
                f"HP:{m['hp']:>4}  ATK:{m['attack']:>3}  DEF:{m['defense']:>3}  "
                f"XP:{m['xp']:>5}  Gil:{m['gil']:>4}"
            )
    return "\n".join(lines)
