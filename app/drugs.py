"""Common generic drug names (Indian and international practice), spelled the standard way.

Used like a built-in vocabulary: near-misses in the transcript ("tell Misartan", "azithro my sin")
are replaced with the exact name. Brand names and specialty drugs belong in each clinician's own
vocabulary instead.
"""

DRUGS = """
aceclofenac acetazolamide acetylcysteine acyclovir adalimumab adrenaline albendazole albuterol alendronate
allopurinol alprazolam amikacin amiodarone amitriptyline amlodipine amoxicillin amphotericin ampicillin
anastrozole apixaban aripiprazole artesunate aspirin atenolol atorvastatin atropine azathioprine azithromycin
baclofen beclomethasone betahistine betamethasone bisoprolol bromhexine budesonide bumetanide buprenorphine
bupropion buspirone cabergoline calcitriol candesartan captopril carbamazepine carbimazole carvedilol cefadroxil
cefalexin cefixime cefpodoxime ceftazidime ceftriaxone cefuroxime celecoxib cetirizine chloroquine
chlorpheniramine chlorthalidone ciprofloxacin citalopram clarithromycin clindamycin clobazam clobetasol
clomiphene clonazepam clonidine clopidogrel clotrimazole clozapine colchicine cyclophosphamide cyclosporine
dabigatran dapagliflozin deflazacort desloratadine dexamethasone dextromethorphan diazepam diclofenac
dicyclomine digoxin diltiazem diphenhydramine domperidone donepezil doxofylline doxycycline duloxetine
empagliflozin enalapril enoxaparin entecavir erythromycin escitalopram esomeprazole etoricoxib famotidine
febuxostat fenofibrate fexofenadine finasteride fluconazole fludrocortisone fluoxetine fluticasone folic
formoterol furosemide gabapentin gentamicin glibenclamide gliclazide glimepiride glipizide glyceryl haloperidol
heparin hydralazine hydrochlorothiazide hydrocortisone hydroxychloroquine hydroxyzine hyoscine ibuprofen
indapamide indomethacin insulin ipratropium irbesartan isoniazid isosorbide itraconazole ivabradine ivermectin
ketoconazole ketorolac labetalol lacosamide lactulose lamotrigine lansoprazole leflunomide letrozole
levetiracetam levocetirizine levofloxacin levonorgestrel levosalbutamol levothyroxine lidocaine linagliptin
linezolid lisinopril lithium loperamide loratadine lorazepam losartan mebendazole mecobalamin mefenamic
meloxicam memantine meropenem mesalamine metformin methotrexate methyldopa methylphenidate methylprednisolone
metoclopramide metolazone metoprolol metronidazole midazolam mirtazapine misoprostol montelukast morphine
moxifloxacin mupirocin mycophenolate naproxen nebivolol nifedipine nitrofurantoin nitroglycerin norethisterone
nystatin ofloxacin olanzapine olmesartan omeprazole ondansetron oseltamivir oxcarbazepine oxytocin
pantoprazole paracetamol paroxetine penicillin perindopril phenobarbital phenytoin pioglitazone piperacillin
piroxicam prasugrel pravastatin prazosin prednisolone prednisone pregabalin primaquine probenecid
prochlorperazine progesterone promethazine propranolol propylthiouracil pyrazinamide pyridoxine quetiapine
rabeprazole ramipril ranitidine rifampicin rifaximin risperidone rivaroxaban rosuvastatin salbutamol salmeterol
sertraline sildenafil simvastatin sitagliptin sodium spironolactone sucralfate sulfasalazine sumatriptan
tacrolimus tadalafil tamoxifen tamsulosin telmisartan tenofovir terbinafine teneligliptin terbutaline
testosterone theophylline thiamine ticagrelor timolol tinidazole tiotropium tizanidine topiramate torsemide
tramadol tranexamic trazodone triamcinolone trimethoprim ursodeoxycholic valacyclovir valproate valsartan
vancomycin venlafaxine verapamil vildagliptin voglibose voriconazole warfarin zinc zolpidem
""".split()
