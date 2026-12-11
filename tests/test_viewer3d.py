"""The 3D viewer page: features that must stay wired (it's JavaScript, so these check the page source;
behaviour was checked by driving it in a browser, see README)."""
from civsim.sim.replay import VIEWER_3D

PAGE = VIEWER_3D.read_text()


def test_m25_views_are_wired():
    assert 'const VIEWS = ["orbit", "fly", "walk", "ride"];' in PAGE
    assert '<button id="view"' in PAGE and "nextView()" in PAGE
    for key in ('k.has("w")', 'k.has("s")', 'k.has("a")', 'k.has("d")', 'k.has("e")', 'k.has("q")'):
        assert key in PAGE
    # fly: W/S zoom along the view, A/D turn, arrows travel level (Cameron's mapping, 14 Nov)
    assert 'if (k.has("w")) move.add(lookDir());' in PAGE and 'if (k.has("a")) CAM.yaw += 1.6 * dt;' in PAGE
    assert 'if (k.has("arrowup")) move.add(flat);' in PAGE
    assert "function groundAt(" in PAGE and "CAM.eye" in PAGE
    assert 'e.key === "ArrowRight" && CAM.view === "orbit"' in PAGE   # arrows step turns only in orbit view


def test_m26_god_toolbar_is_wired():
    for tool in ("rain", "clear", "ignite", "douse", "food", "move", "bless", "step"):
        assert f'data-god="{tool}"' in PAGE
    assert "inst.userData.tiles = list;" in PAGE and "function pickTile(" in PAGE
    assert "control({ god: cmd })" in PAGE and "if (godClick(e)) return;" in PAGE
    assert '$("godBtn").hidden = false;' in PAGE                      # live worlds only


def test_m27_play_panel_is_wired():
    assert '<section class="play card" id="playPanel"' in PAGE and 'id="playAs"' in PAGE
    for call in ("play: { as: pid }", "play: { choose: b.dataset.key }", "play: { say: {", "play: { release: true }",
                 'fetch("/player")'):
        assert call in PAGE


def test_m29_grid_pieces_render_by_storey():
    assert "function gridPiece(" in PAGE and "const STOREY = 0.62;" in PAGE
    assert 'if (at >= 0) return gridPiece(' in PAGE
    for shape in ('"door"', '"post"', '"stairs"', '"hearth"', '"bed"', '"chest"'):
        assert f"shape === {shape}" in PAGE


def test_m30_hearths_smoke():
    assert "puff.userData.smoke" in PAGE and "const sm = o.userData.smoke," in PAGE and "FLICKER.smoke.push(o)" in PAGE


def test_m31_stations_render():
    for shape in ("workbench", "kiln", "rack", "smelter", "loom"):
        assert f'shape === "{shape}"' in PAGE
    assert "m_bricks" in PAGE and "m_planks" in PAGE


def test_smooth_terrain_on_hex_worlds():
    assert "function fineLand(" in PAGE and "function surfaceAt(" in PAGE
    assert 'SMOOTH = grid === "hex";' in PAGE                       # square worlds keep hex prisms
    assert "hit.object.userData.smooth ? nearestTile(" in PAGE     # god mode still picks tiles
    assert "function pad(" in PAGE and "pad(g, bx, by);" in PAGE  # levelled ground under buildings


def test_the_hud_is_one_grid_so_panels_never_overlap():
    import re
    css = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
    assert '"bar bar bar" "god god panel" "side . panel" "feed play corner"' in css   # (side: party card, hotbar)
    # only the HUD itself, name tags and speech bubbles (C1) are fixed; every panel is a cell of the grid
    fixed = re.findall(r"([.#][\w-]+)\s*\{[^}]*position:\s*fixed", css)
    assert fixed == ["#loading", ".helpcard", ".hud", ".notice", ".tag", ".say", "#ticker", "#directing", ".place", ".gallery"], fixed
    # (+ news ticker, director badge; the loading screen and the help card are modal overlays, U2-U3)
    hud = PAGE[PAGE.index('<div class="hud" id="hud">'):PAGE.index('<div id="tags">')]
    for el in ('class="bar card"', 'id="god"', 'id="panel"', 'class="feed card"', 'id="playPanel"', 'id="minimap"', 'id="perf"'):
        assert el in hud, el
    assert "@media (max-width: 760px)" in css                  # one column on phones


def test_ride_along_keeps_the_person_out_of_the_middle():
    assert "over the right shoulder" in PAGE
    assert 'if (focus && CAM.view !== "ride")' in PAGE           # no name tag over the person you ride with


def test_panels_minimise_and_hide():
    for key in ("play", "panel", "feed"):
        assert f'minBtn("{key}")' in PAGE or f'data-min="{key}"' in PAGE, key
    assert ".card.min > :not(.head) { display: none !important; }" in PAGE      # a minimised card keeps its header
    assert '<h3 class="head">${minBtn("play")}Playing' in PAGE                 # play folds to its status line
    assert 'el.classList.toggle("min", MIN.play)' in PAGE                       # and stays folded when redrawn
    assert ".hud.bare > :not(.bar) { display: none !important; }" in PAGE      # H: only the toolbar
    assert 'id="panels"' in PAGE and '(e.key === "h" || e.key === "H")' in PAGE
    assert 'localStorage.setItem("civsim.min"' in PAGE and "try {" in PAGE      # remembered, if storage allows


def test_overlays_lie_on_the_ground_and_q_e_turn_while_walking():
    # caves, rivers and roads are draped over the land (not flat plates at a tile's centre height)
    assert PAGE.count("drapedHex(pos,") >= 4
    cave = PAGE[PAGE.index("function caveMesh"):PAGE.index("function caveMouths")]
    assert "depthTest: false" not in cave and "drapedHex" in cave       # hills hide the tunnels behind them
    walk = PAGE[PAGE.index("if (walk) {                                     // walk"):PAGE.index("} else {                                        // fly")]
    assert '(qe && k.has("q")) || k.has("arrowleft")) CAM.yaw +=' in walk and '(qe && k.has("e")) || k.has("arrowright")) CAM.yaw -=' in walk
    assert 'const qe = !(LIVE && liveStatus?.player);' in walk          # (playing someone, E talks)
    assert 'k.has("arrowup")) CAM.pitch' in walk and 'k.has("arrowdown")) CAM.pitch' in walk   # arrows look up and down
    assert 'k.has("arrowup")) move' not in walk


def test_the_viewer_keeps_its_load_down():
    # animals are instanced (one mesh per species and part), not a mesh each
    assert "function drawAnimals()" in PAGE and "new THREE.InstancedMesh(GEO.animal" in PAGE
    assert "const ANIMAL_MODEL = { deer:" in PAGE                                   # V6: real models where we have them
    assert "function animalMesh(" not in PAGE
    # water comes in blocks that can be culled, one triangle per wedge
    assert "const WATER_BLOCK = 64;" in PAGE and "(x, z) => surfaceAt(x, z) + lift, 1)" in PAGE
    # the walk view's fine ground samples each point once, and reaches less far
    hero = PAGE[PAGE.index("function buildHeroTile"):PAGE.index("function heroTileDistance")]
    assert hero.count("heroHeight(") == 1
    assert "medium: { pixelRatio: 1.5, aa: true, shadow: 2048, reach: 0.85, people: 60, hero: 36, ao: 0, cascades: 1" in PAGE
    assert "glow.setResolutionScale?.(Q.bloom" in PAGE              # medium cut after measured GPU costs
    # each part of the frame is timed (F shows the slowest)
    assert 'T("animals", drawAnimals)' in PAGE and "PERF.parts.render" in PAGE


def test_every_view_shares_one_look():
    # V1 of docs/visual-plan.md: tone mapping, AO and bloom for every view; a painted sky with stars and a moon;
    # lanterns and firelight after dark
    for needle in ("function lookPipeline()", "function lookSky()", "function updateLook()", "function drawLanterns(",
                   "function fireLights(", 'import { bloom } from "three/addons/tsl/display/BloomNode.js";'):
        assert needle in PAGE, needle
    draw = PAGE[PAGE.index("function drawFrame()"):PAGE.index("// ------------------------------------------------------------------ minimap")]
    assert "lookPipeline()" in draw and "if (!HERO.on) { renderer.render" not in draw    # no plain path for map views


def test_towns_and_forests_look_their_part():
    # V3, V5 of docs/visual-plan.md
    for needle in ("function treeKind(", "function groundCover(", "function homeLook(", "function plinth(",
                   "DOOR_TURN", '(type === "castle" || type === "citadel") && MODELS.wall'):
        assert needle in PAGE, needle
    assert 'if (tier === "village") return r < 0.6 ? "cottage"' in PAGE                  # homes grow with the town
    from civsim.sim import assets
    import json as J
    b = J.loads(assets.BUNDLE.read_text())
    for k in ("f_pine", "f_leafy", "f_wide", "f_bush", "f_grass", "b_house", "b_cottage"):
        assert k in b["kinds"], k
    assert len(b["kinds"]["b_castle"]) == 4                                                # every band its colour
    assert b["kinds"]["b_tavern"] == ["mk_tavern"] and b["kinds"]["b_library"] == ["mk_library"]   # V9: MegaKit, roofs tinted


def test_the_sea_has_shallows_foam_and_waves():
    # V4 of docs/visual-plan.md
    sea = PAGE[PAGE.index("function seaMaterial("):PAGE.index("function drapedHex(")]
    for needle in ("const foam = smoothstep(", "m.positionNode = positionLocal.add(", "flatShading: true", "blur(land, 1)"):
        assert needle in sea, needle


def test_the_ground_is_low_poly_and_grassy():
    # V2 of docs/visual-plan.md
    assert "CH.mat ||= landLook();" in PAGE and "flatShading: true, roughness: 0.95" in PAGE
    assert "function updateGrass()" in PAGE and 'T("grass", updateGrass)' in PAGE
    assert "rangeFogFactor(45, 140)" in PAGE                         # walk-view fog no longer tied to the bubble


def test_rivers_flow_downhill_and_lakes_stay_still():
    # V4 of docs/visual-plan.md
    assert "function downhill(x, y)" in PAGE and "function flowingWater()" in PAGE
    water = PAGE[PAGE.index("function flowingWater()"):PAGE.index("const WATER_BLOCK")]
    assert 'attribute("flow", "vec2")' in water and "time" in water


def test_rain_snow_and_smoke_follow_the_camera():
    # V6 of docs/visual-plan.md: weather falls in a box round the camera (on the GPU); smoke from fires and hearths
    for needle in ("function precipMesh(kind)", "function precipKind(f)", 'T("weather", () => { followWeather();',
                   "function updateSmoke(now)", 'T("smoke", () => updateSmoke(now))'):
        assert needle in PAGE, needle
    assert "LineSegments(geo, M.rain)" not in PAGE                       # the old map-wide rain is gone


def test_forests_reach_the_horizon():
    # V8 of docs/visual-plan.md: past the decor ring, one cheap tree per wooded tile, coloured by season
    for needle in ("function farForest(ch, season)", "function updateFar(t)", "updateFar(t);", "if (ch.far) dropFar(ch);"):
        assert needle in PAGE, needle
    assert "FAR_DIST = 290 * Q.reach" in PAGE
    assert "function fillFar()" in PAGE and "function farMesh(kind, need)" in PAGE   # V11: one mesh per kind, not per chunk


def test_white_water_and_colours_applied_once():
    # V12: rapids and falls churn white; node materials must not also set vertexColors (three multiplies again)
    water = PAGE[PAGE.index("function flowingWater()"):PAGE.index("const WATER_BLOCK")]
    assert "rapid" in water and "churn" in water
    land = PAGE[PAGE.index("function landLook()"):PAGE.index("// V2: grass blades")]
    assert "vertexColors: true, flatShading" not in land
    assert "m.colorNode = instanceColor" not in PAGE
    assert "shadow.normalBias = 0.04" in PAGE


def test_roads_are_footpaths_not_hexes():
    # V12: worn tiles linked by a seeded spanning tree, drawn as strips; no hexagon per tile
    roads = PAGE[PAGE.index("function drawRoads(f)"):PAGE.index("// T7: the cave view")]
    assert "spanning tree" in roads and "drapedHex(" not in roads


def test_art_is_instanced():
    art = PAGE[PAGE.index("function drawArt(f)"):PAGE.index("function drawSites(f)")]
    assert "new THREE.InstancedMesh(ART.geo[kind], ART.mat, list.length)" in art and "new THREE.Mesh(" not in art


def test_settled_animals_cost_nothing():
    # V12: animals that have arrived are skipped; their instances rebuild only on change, within view range
    assert "a.species && a.settled === a.t0 && a.vk === vk" in PAGE
    assert "if (!ANIM.dirty && ANIM.at && ANIM.at.distanceToSquared(c) < 64) return;" in PAGE


def test_clouds_drift_overhead():
    # V13: one mesh of low-poly puffs, wrapped round the camera and moved on the GPU, tinted by hour and weather
    assert "function cloudMesh()" in PAGE and "updateClouds(night, dusk)" in PAGE
    clouds = PAGE[PAGE.index("function cloudMesh()"):PAGE.index("function updateClouds(")]
    assert "fog: false" in clouds and "m.opacityNode" in clouds


def test_art_labels_only_up_close():
    assert "arts.slice(0, 4)" in PAGE and "if (d <= 16) arts.push" in PAGE


def test_birds_wheel_overhead_by_day():
    assert "function birdMesh()" in PAGE and "updateBirds(night)" in PAGE
    assert "BIRDS.mesh.visible = !BELOW.on && night < 0.5 && !rain" in PAGE


def test_2d_viewer_draws_people_it_has_not_met():
    # live frames can carry a newborn before the replay's people list has them
    page2d = (VIEWER_3D.parent / "viewer.html").read_text()
    assert 'P = R.people[id] || { color: "#888", name: id }' in page2d and 'R.people[id]?.color || "#888"' in page2d


def test_snow_lies_in_winter():
    # V14: snow on level ground and roofs through winter, melting in spring; grass buried when it's deep
    assert "function updateSnow(f)" in PAGE and "updateSnow(R.frames[frame])" in PAGE
    land = PAGE[PAGE.index("function landLook()"):PAGE.index("// V2: grass blades")]
    assert "SNOWY.amount" in land and "(SNOWY.amount?.value ?? 0) < 0.45" in PAGE


def test_leaves_turn_with_the_seasons():
    # V14: leafy models' greens shift to the season's colour; far forests use the same autumn colour
    assert "function leafMaterial(orig)" in PAGE and "turnLeaves(R.frames[frame])" in PAGE
    assert "part.material = leafMaterial(part.material)" in PAGE


def test_unlit_things_darken_at_night():
    assert "(1 - 0.82 * (LOOK.night || 0))" in PAGE and "emissiveIntensity = 1 - 0.88 * (LOOK.night || 0)" in PAGE


def test_first_view_is_where_people_are():
    assert "the person with most others within 15 tiles" in PAGE


def test_haze_starts_past_what_you_look_down_on():
    assert "scene.fog.near = 70 + up * 1.1; scene.fog.far = 280 + up * 1.8;" in PAGE


def test_snow_settles_on_roofs_and_rocks():
    assert "function snowMaterial(orig)" in PAGE and 'kind.startsWith("b_") || SNOW_ON.has(kind)' in PAGE


def test_grass_sways_together_and_gently():
    # it shimmered like rain: per-blade phase, fast and large; now a phase from where each blade stands
    grass = PAGE[PAGE.index("function grassMesh(n)"):PAGE.index("function updateGrass()")]
    assert 'attribute("wind", "float")' in grass and "instanceIndex" not in grass
    assert "wind.array[i] = x * 0.35 + z * 0.22" in PAGE


def test_walk_view_is_cheaper():
    # resolution follows the frame rate; cascades by quality; far forests only to walk view's fog
    assert "function adaptResolution(now)" in PAGE and "adaptResolution(now);" in PAGE
    assert "cascades: Q.cascades" in PAGE and "cascades: 1, bloom: 0.25 }" in PAGE
    assert "function farReach() { return HERO.on ? 150 : FAR_DIST; }" in PAGE


def test_walk_view_has_the_low_poly_look():
    # V15: walk view's ground is the map views' land material (no photo textures or photographed sky)
    tile = PAGE[PAGE.index("function buildHeroTile("):PAGE.index("function heroTileDistance(")]
    assert "CH.mat ||= landLook()" in tile and "heroMaterial()" not in tile
    enter = PAGE[PAGE.index("function enterHero()"):PAGE.index("function enterHero()") + 400]
    assert "loadHeroTextures();" not in enter
    assert "renderer.toneMappingExposure = 0.95 * TUNE.exposure;" in PAGE


def test_space_jumps_in_walk_view():
    assert 'e.key === " " && CAM.view === "walk"' in PAGE and "CAM.jumpV = JUMP.speed" in PAGE
    assert "space to jump" in PAGE


def test_towns_have_squares_paths_and_their_peoples_look():
    # V16: doors face a worn path (or the middle of town); a market square in villages and towns; each kind of
    # people its own colours for plaster, timber, stone and roof
    assert "function doorFacing(bx, by, town, roads)" in PAGE and "DOORS.set(" in PAGE
    assert "function marketSquares(squares, built)" in PAGE and "marketSquares(squares, built);" in PAGE
    for kind in ("hill folk", "mountain delvers", "river folk", "coast folk", "steppe riders", "forest folk"):
        assert f'"{kind}": {{ plaster:' in PAGE, kind
    assert "Object.values(f.settlements || {}).map((t) => [t.pos, t.tier])" in PAGE   # homes regrow when a town does


def test_a_persons_family_over_the_generations():
    # L8: parents, grandparents, siblings, children, grandchildren and their line; click a living one to follow
    assert "function familyTab(pid, f)" in PAGE and 'data-tab="family"' in PAGE and "[data-kin]" in PAGE


def test_leaders_are_marked_up_close():
    assert "society?.leaders" in PAGE and 'class="tag leader"' in PAGE


def test_sparks_over_smithies_and_fires():
    assert "function drawSparks(now)" in PAGE and 'sparks: burning || type === "smithy" || type === "fire"' in PAGE


def test_woods_have_clearings():
    assert "function woodShape(terr, x, y)" in PAGE and "woodShape(T[rows[y][x]], x, y) === 0" in PAGE


def test_scree_on_steep_slopes():
    assert "scree: loose rock on steep, bare slopes" in PAGE


def test_q5_debris_when_buildings_come_down():
    assert "function debrisWatch(f)" in PAGE and "debrisWatch(f); drawGraves(f); drawBuildings(f)" in PAGE
    assert "frame === DEBRIS.prevFrame + 1" in PAGE           # only when time runs forward, not when scrubbing
    assert 'T("debris", () => debrisStep(dt))' in PAGE


def test_dungeon_interiors():
    assert 'id="insideBtn"' in PAGE and "function buildInside(s)" in PAGE and "ROOM_FURNITURE" in PAGE
    assert "if (INSIDE.on) {" in PAGE                         # drawFrame keeps the dark look below
    for kind in ("d_floor", "d_barrel", "d_coins", "d_arms"):
        assert f"{kind}:" in PAGE


def test_strongholds_snapshot_names_dungeon_rooms():
    import json as _json
    from civsim.world.gen import generate
    from civsim.world.world import World
    w = World(_json.loads(_json.dumps(generate(seed=3, width=96, height=72, founders=4, bands=2, geo=True, peoples=True,
                                                strongholds=True))), seed=1)
    d = next(v for v in w.snapshot()["strongholds"].values() if v["kind"] == "dungeon")
    assert len(d["room_kinds"]) == d["rooms"] and d["room_kinds"][-1] == "vault"


def test_q7_settings_for_players():
    assert 'id="settingsBtn"' in PAGE and "async function settingsPanel()" in PAGE
    for label in ("resolution cap", "news ticker", "name tags", "speech bubbles"):
        assert label in PAGE


def test_m33_build_mode():
    assert "function buildTarget(e)" in PAGE and "gridPiece(BUILD.shape, BUILD.material, t.slot, BUILD.level, false)" in PAGE
    assert "play: { check: {" in PAGE and "play: { build: {" in PAGE and 'id="bToggle"' in PAGE


def test_photo_mode():
    assert "async function takePhoto()" in PAGE and 'renderer.domElement.toBlob(r, "image/png")' in PAGE


def test_lineage_time_lapse_in_the_family_tab():
    assert "function lineageFigures(line)" in PAGE and "Looks down the line" in PAGE
    from civsim.evo import looks
    src = open(looks.__file__).read()
    for gene in ("skin", "hair_hue", "hair_light", "height", "build"):
        assert f'"{gene}"' in src                               # the genes the figures are drawn from


def test_q6_procedural_masonry():
    assert "function masonry(hex" in PAGE and "mx_noise_float" in PAGE and "stone = masonry(" in PAGE


def test_festival_bonfire():
    assert "function festivalTick(now)" in PAGE and 'T("festivals", () => festivalTick(now))' in PAGE


def test_strongholds_are_labelled():
    assert "for (const s of Object.values(f?.strongholds || {})) {       // strongholds of an older age: name" in PAGE
    assert "held by nobody" in PAGE and "rooms searched" in PAGE


def test_strongholds_on_the_minimap():
    assert "for (const st of Object.values(f.strongholds || {})) {     // strongholds: a square" in PAGE


def test_ux_review_fixes_are_in_place():
    """docs/ux-plan.md U1-U10."""
    css = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
    assert "[hidden] { display: none !important; }" in css                          # U1: god bar no longer always shows
    assert 'id="loading"' in PAGE and "function loadStage" in PAGE and "doneLoading();" in PAGE   # U2
    assert 'id="helpBtn"' in PAGE and "function showHelp" in PAGE and "civsim.welcomed" in PAGE   # U3
    assert 'localStorage.getItem("civsim.perf") === "1"' in PAGE                    # U4: readout off unless asked
    assert 'aria-label="Time"' in PAGE and 'aria-label="Options"' in PAGE            # U5: grouped toolbar
    assert "FEED_QUIET" in PAGE and 'id="feedMode"' in PAGE                          # U6
    assert "function declutter" in PAGE                                               # U7
    assert '"text size"' in PAGE and '"calm motion"' in PAGE                          # U10


def test_the_2d_viewer_zooms_pans_finds_and_links():
    from civsim.sim.replay import VIEWER
    page = VIEWER.read_text()
    assert "function setupMap" in page and "function zoomBy" in page and 'addEventListener("wheel"' in page
    assert "function landImage" in page and "DETAIL_TILES" in page                   # big worlds: land as an image
    assert 'id="find"' in page and 'href="/3d"' in page and 'href="/paper"' in page
    assert "Loading the world" in page and "The charts fill in" in page


def test_grass_off_rocks_only_and_decor_batched():
    assert "GRASS = { mesh: null, at: null, radius: 14, step: 0.22, light: null, on: false }" in PAGE
    assert "const TRUNKS = { f_rock: 0.25 };" in PAGE                     # trees no longer block walking
    assert "function batchDecor" in PAGE and 'T("batch", batchDecor)' in PAGE and 'get("batch") === "1"' in PAGE
