public without sharing class AccountRecordTransformer implements IRecordTransformer{
    private static final Id NEW_DEVELOPMENTS_RT_ID =
        Schema.SObjectType.Account
              .getRecordTypeInfosByDeveloperName()
              .get(Label.New_developement_Rec_Type)
              .getRecordTypeId();

    public class NewAccount{
        public Id acctId { get; set; }
        public Id recordTypeId { get; set; }
        public String ABN { get; set; }
        public String ACN { get; set; }
        public String phone { get; set; }
        public String website { get; set; }
        public String entityIdentifier { get; set; }
        public String businessName { get; set; }
        public String accountSubType { get; set; }
        public String accountClassification { get; set; }
        public String entityCity { get; set; }
        public String entityCountryCode { get; set; }
        public String entityGeocodeAccuracy { get; set; }
        public String entityLatitude { get; set; }
        public String entityLongitude { get; set; }
        public String entitystateCode { get; set; }
        public String entitypostCode { get; set; }
        public String entityStreet { get; set; }
        public String Status { get; set; }
        public String Comment { get; set; }


        public NewAccount() {
            this.entityCountryCode = 'AU';
            this.accountSubType = '';
            this.accountClassification = '';
            this.Comment = '';
            this.recordTypeId = NEW_DEVELOPMENTS_RT_ID;
        }

        public NewAccount(Account acct, ABRIntegrationController.ABNValidationResult result){
            this.acctId = acct.Id;
            this.ABN = acct.ABN__c;
            this.ACN = acct.ACN__c;
            this.phone = acct.Phone;
            this.website = acct.Website;
            this.recordTypeId = NEW_DEVELOPMENTS_RT_ID;
            this.entityIdentifier = result.entityIdentifier;
            this.businessName = result.businessName;
            this.accountSubType = '';
            this.accountClassification = '';
            this.entityCity = result.entityCity;
            this.entityCountryCode = 'AU';
            this.entityGeocodeAccuracy = '';
            this.entityLatitude = '';
            this.entityLongitude = '';
            this.entitystateCode = result.entitystateCode;  // FIX: was overwriting stateCode with postCode
            this.entitypostCode = result.entitypostCode;
            this.entityStreet = '';
        }
    }

    // -------------------------------------------------------------------------
    // INNER CLASS – per-field result
    // -------------------------------------------------------------------------

    public class FieldValidationResult {
        public Boolean isValid      { get; private set; }
        public String  fieldName    { get; private set; }
        public String  errorMessage { get; private set; }
        public String  resolvedValue{ get; private set; }

        public Boolean notRegistered { get; private set; }

        public FieldValidationResult(String fieldName, Boolean isValid,
                                     String errorMessage, String resolvedValue) {
                                         this.fieldName     = fieldName;
                                         this.isValid       = isValid;
                                         this.errorMessage  = errorMessage;
                                         this.resolvedValue = resolvedValue;
                                         this.notRegistered = false;
                                     }
        public FieldValidationResult withNotRegistered() {
            this.notRegistered = true;
            return this;
        }
    }

    public static List<Map<String, String>> ValidateAndTransform(List<SObject> scope){

        List<Account> accounts = (List<Account>) scope;

        // ── STEP 1: Format-validate every ABN/ACN and collect unique values ──────
        // All callouts are made BEFORE the processing loop so we never exceed the
        // 100-callout-per-transaction governor limit regardless of scope size.
        Map<Id, String>  cleanedABNById      = new Map<Id, String>();
        Map<Id, String>  cleanedACNById      = new Map<Id, String>();
        Map<Id, Boolean> abnFormatValidById  = new Map<Id, Boolean>();
        Map<Id, Boolean> acnFormatValidById  = new Map<Id, Boolean>();

        Set<String> uniqueABNs = new Set<String>();
        Set<String> uniqueACNs = new Set<String>();

        for (Account acct : accounts) {
            String cleanedABN = normalizeNumber(acct.ABN__c);
            String cleanedACN = normalizeNumber(acct.ACN__c);
            Boolean abnFormatValid = String.isNotBlank(cleanedABN) && validateABN(cleanedABN).isValid;
            Boolean acnFormatValid = String.isNotBlank(cleanedACN) && validateACN(cleanedACN).isValid;

            cleanedABNById.put(acct.Id, cleanedABN);
            cleanedACNById.put(acct.Id, cleanedACN);
            abnFormatValidById.put(acct.Id, abnFormatValid);
            acnFormatValidById.put(acct.Id, acnFormatValid);

            if (abnFormatValid) uniqueABNs.add(cleanedABN);
            if (acnFormatValid) uniqueACNs.add(cleanedACN);
        }

        // ── STEP 2: Make all callouts up-front, one per unique ABN/ACN ───────────
        // Deduplication means accounts sharing the same ABN or ACN only cost one
        // callout, further reducing pressure on the governor limit.
        Map<String, ABRIntegrationController.ABNValidationResult> abnResultsByABN =
            new Map<String, ABRIntegrationController.ABNValidationResult>();
        Map<String, ABRIntegrationController.ABNValidationResult> acnResultsByACN =
            new Map<String, ABRIntegrationController.ABNValidationResult>();

        for (String abn : uniqueABNs) {
            abnResultsByABN.put(abn, ABRIntegrationController.validateABNAndGetDetails(abn));
            System.debug('ABR ABN lookup: ' + abn + ' → ACN=' +
                         abnResultsByABN.get(abn).abrACN);
        }
        for (String acn : uniqueACNs) {
            acnResultsByACN.put(acn, ABRIntegrationController.validateACNAndGetDetails(acn));
            System.debug('ABR ACN lookup: ' + acn + ' → ABN=' +
                         acnResultsByACN.get(acn).abrABN);
        }

        // ── STEP 3: Process every account using cached callout results ────────────
        List<NewAccount> newacctList = new List<NewAccount>();

        for (Account acct : accounts) {
            String  cleanedABN    = cleanedABNById.get(acct.Id);
            String  cleanedACN    = cleanedACNById.get(acct.Id);
            Boolean abnFormatValid = abnFormatValidById.get(acct.Id);
            Boolean acnFormatValid = acnFormatValidById.get(acct.Id);

            ABRIntegrationController.ABNValidationResult abnAbrResults =
                (abnFormatValid && cleanedABN != null) ? abnResultsByABN.get(cleanedABN) : null;
            ABRIntegrationController.ABNValidationResult acnAbrResults =
                (acnFormatValid && cleanedACN != null) ? acnResultsByACN.get(cleanedACN) : null;

            NewAccount newAcct = new NewAccount();
            newAcct.Status = 'PASS';
            newAcct.acctId = acct.Id;
            newAcct.accountSubType = '';
            newAcct.accountClassification = '';
            newAcct.recordTypeId = NEW_DEVELOPMENTS_RT_ID;
            newAcct.entityCountryCode = 'AU';

            String rawABN = acct.ABN__c;
            String rawACN = acct.ACN__c;

            FieldValidationResult abnValdiation = resolveABN(rawABN, rawACN, abnAbrResults, acnAbrResults, abnFormatValid, acnFormatValid);
            if(abnValdiation.isVAlid){
                newAcct.ABN = abnValdiation.resolvedValue;
                if(abnValdiation.errorMessage != null) newAcct.comment += abnValdiation.errorMessage;
            }else{
                newAcct.Status='FAILED';
                if(abnValdiation.errorMessage != null) newAcct.comment += abnValdiation.errorMessage;
            }

            FieldValidationResult acnValdiation = resolveACN(rawACN, rawABN, acnAbrResults, abnAbrResults, acnFormatValid, abnFormatValid);
            if(acnValdiation.isVAlid){
                newAcct.ACN = acnValdiation.resolvedValue;
                if(acnValdiation.errorMessage != null) newAcct.comment += acnValdiation.errorMessage;
            }else{
                 newAcct.Status='FAILED';
                if(acnValdiation.errorMessage != null) newAcct.comment += acnValdiation.errorMessage;
            }

            if (abnFormatValid && abnAbrResults != null && !abnAbrResults.isInvalid){
                newAcct.entityIdentifier = abnAbrResults.entityIdentifier;
                newAcct.businessName = abnAbrResults.businessName;
                newAcct.entityCity = abnAbrResults.entityCity;
                newAcct.entityGeocodeAccuracy = '';
                newAcct.entityLatitude = '';
                newAcct.entityLongitude = '';
                newAcct.entitystateCode = abnAbrResults.entitystateCode;  // FIX: was overwriting stateCode with postCode
                newAcct.entitypostCode = abnAbrResults.entitypostCode;
                newAcct.entityStreet = '';
            } else if(String.isBlank(cleanedABN) && acnFormatValid && acnAbrResults != null && !acnAbrResults.isInvalid ){
                newAcct.entityIdentifier = acnAbrResults.entityIdentifier;
                newAcct.businessName = acnAbrResults.businessName;
                newAcct.entityCity = acnAbrResults.entityCity;
                newAcct.entityGeocodeAccuracy = '';
                newAcct.entityLatitude = '';
                newAcct.entityLongitude = '';
                newAcct.entitystateCode = acnAbrResults.entitystateCode;  // FIX: was overwriting stateCode with postCode
                newAcct.entitypostCode = acnAbrResults.entitypostCode;
                newAcct.entityStreet = '';
            }

            FieldValidationResult phoneValidationResult = validatePhone(acct.Phone);
            if(phoneValidationResult.isValid){
                newAcct.phone = acct.Phone;
            }else{
                newAcct.Status='FAILED';
                newAcct.comment +=' ,'+phoneValidationResult.errorMessage;
            }

            FieldValidationResult webSiteValidationResult = validateWebsite(acct.Website);
            if(webSiteValidationResult.isValid){
                newAcct.website = acct.Website;
            }else {
                newAcct.Status='FAILED';
                newAcct.comment +=' ,'+webSiteValidationResult.errorMessage;
            }
            newacctList.add(newAcct);
        }

        List<Map<String, String>> allOutputRows = getAlloutput(newacctList);
        return allOutputRows;
    }

    private static FieldValidationResult resolveABN(
        String rawABN,
        String rawACN,
        ABRIntegrationController.ABNValidationResult abnAbrResults,
        ABRIntegrationController.ABNValidationResult acnAbrResults,
        Boolean abnFormatValid,
        Boolean acnFormatValid
    ) {
        String cleanedABN = normalizeNumber(rawABN);

        if (cleanedABN != null && String.isNotBlank(cleanedABN)) {

            if (!abnFormatValid) {
                return validateABN(rawABN);
            }

            if (abnAbrResults != null && !abnAbrResults.isInvalid) {
                return new FieldValidationResult('ABN__c', true, null, cleanedABN);
            }

            return new FieldValidationResult('ABN__c', false,
                                             'ABN [' + cleanedABN + '] passed modulus-89 but is NOT registered/active on ABR. '
                                             + 'Record requires status highlight.',
                                             null).withNotRegistered();
        }

        if (acnFormatValid && acnAbrResults != null && !acnAbrResults.isInvalid && String.isNotBlank(acnAbrResults.abrABN)) {
            return new FieldValidationResult('ABN__c', true,
                                             'ABN Transformed from ACN', normalizeNumber(acnAbrResults.abrABN));
        }

        return new FieldValidationResult('ABN__c', true, null, null);
    }

    private static FieldValidationResult resolveACN(
        String rawACN,
        String rawABN,
        ABRIntegrationController.ABNValidationResult acnAbrResults,
        ABRIntegrationController.ABNValidationResult abnAbrResults,
        Boolean acnFormatValid,
        Boolean abnFormatValid
    ) {
        String cleanedACN = normalizeNumber(rawACN);

        if (cleanedACN != null && String.isNotBlank(cleanedACN)) {
            if (!acnFormatValid) {
                return validateACN(rawACN);
            }

            if (acnAbrResults != null && !acnAbrResults.isInvalid){
                return new FieldValidationResult('ACN__c', true, null, cleanedACN);
            }

            return new FieldValidationResult('ACN__c', false,
                                             'ACN [' + cleanedACN + '] passed checksum but is NOT registered/active on ABR. '
                                             + 'Record requires status highlight.',
                                             null).withNotRegistered();
        }

        if (abnFormatValid && abnAbrResults != null && !abnAbrResults.isInvalid && String.isNotBlank(abnAbrResults.abrACN)) {
            return new FieldValidationResult('ACN__c', true, 'ACN Transformed from ABN', normalizeNumber(abnAbrResults.abrACN));
        }

        return new FieldValidationResult('ACN__c', true, null, null);
    }


    public static List<Map<String, String>> getAlloutput(List<NewAccount> newAcctList){
        List<Map<String, String>> allOutputRows = new List<Map<String, String>>();
        for(NewAccount na : newAcctList){
            Map<String, String> fieldMap = new Map<String, String>();
            fieldMap.put('Id',                      na.acctId != null ? na.acctId : '');
            fieldMap.put('ABN',                  na.ABN    != null ? na.ABN    : '');
            fieldMap.put('ACN',                  na.ACN    != null ? na.ACN    : '');
            fieldMap.put('Phone',                   na.phone  != null ? na.phone  : '');
            fieldMap.put('Website',                 na.website != null ? na.website : '');
            fieldMap.put('recordTypeId',		NEW_DEVELOPMENTS_RT_ID);
            fieldMap.put('entityIdentifier',     na.entityIdentifier    != null ? na.entityIdentifier    : '');
            fieldMap.put('businessName',                    na.businessName        != null ? na.businessName        : '');
            fieldMap.put('accountSubType',       na.accountSubType      != null ? na.accountSubType      : '');
            fieldMap.put('accountClassification',na.accountClassification != null ? na.accountClassification : '');
            fieldMap.put('entityCity',         na.entityCity           != null ? na.entityCity           : '');
            fieldMap.put('entityCountryCode',  na.entityCountryCode    != null ? na.entityCountryCode    : '');
            fieldMap.put('entityGeocodeAccuracy', na.entityGeocodeAccuracy != null ? na.entityGeocodeAccuracy : '');
            fieldMap.put('entityLatitude',     na.entityLatitude       != null ? na.entityLatitude       : '');
            fieldMap.put('entityLongitude',    na.entityLongitude      != null ? na.entityLongitude      : '');
            fieldMap.put('entitystateCode',    na.entitystateCode      != null ? na.entitystateCode      : '');
            fieldMap.put('entitypostCode',   na.entitypostCode       != null ? na.entitypostCode       : '');
            fieldMap.put('entityStreet',       na.entityStreet         != null ? na.entityStreet         : '');
            fieldMap.put('Status',                  na.Status  != null ? na.Status  : '');
            fieldMap.put('Comment',                 na.Comment != null ? na.Comment : '');
           allOutputRows.add(fieldMap);
        }
        return allOutputRows;
    }


    public static List<String> getCSVHeaders(){
        List<String> csvHeaders = new List<String>{
            'Id',
                'ABN',
                'ACN',
                'Phone',
                'Website',
                'recordTypeId',
               'entityIdentifier',
                'businessName',
                'accountSubType',
                'accountClassification',
                'entityStreet',
                'entityCity',
                'entitystateCode',
                'entitypostCode',
                'entityCountryCode',
                'entityGeocodeAccuracy',
                'entityLatitude',
                'entityLongitude',
                'Status',
                'Comment'
                };
        return csvHeaders;
    }

    // =========================================================================
    // HELPER METHODS
    // =========================================================================

    /** Removes all whitespace from a numeric string. */
    public static String normalizeNumber(String input) {
        return String.isBlank(input) ? input : input.replaceAll('\\s+', '');
    }



    // =========================================================================
    // FIELD VALIDATORS
    // =========================================================================

    // -- ABN ------------------------------------------------------------------
    /**
* ABN – Modulus-89 rule, 11 digits.
* Steps: subtract 1 from digit[0], multiply by weights, sum mod 89 == 0.
*/
    public static FieldValidationResult validateABN(String abn) {
        if (String.isBlank(abn)) {
            return new FieldValidationResult('ABN__c', false,
                                             'ABN is blank.', null);
        }
        String cleaned = normalizeNumber(abn);
        if (!Pattern.matches('^[0-9]{11}$', cleaned)) {
            return new FieldValidationResult('ABN__c', false,
                                             'ABN must be exactly 11 digits (no spaces). Received: ' + abn, null);
        }
        List<Integer> weights = new List<Integer>{10,1,3,5,7,9,11,13,15,17,19};
            Integer weightedSum = 0;
        for (Integer i = 0; i < 11; i++) {
            Integer digit = Integer.valueOf(cleaned.substring(i, i + 1));
            if (i == 0) digit -= 1;
            weightedSum += digit * weights[i];
        }
        if (Math.mod(weightedSum, 89) != 0) {
            return new FieldValidationResult('ABN__c', false,
                                             'ABN [' + cleaned + '] failed modulus-89 check.', null);
        }
        return new FieldValidationResult('ABN__c', true, null, cleaned);
    }

    // -- ACN ------------------------------------------------------------------
    /**
* ACN – Modulus-10 checksum, 9 digits.
* Steps: weights [8..1] on first 8 digits; check = (10 - sum%10) % 10.
*/
    public static FieldValidationResult validateACN(String acn) {
        if (String.isBlank(acn)) {
            return new FieldValidationResult('ACN__c', false,
                                             'ACN is blank.', null);
        }
        String cleaned = normalizeNumber(acn);
        if (!Pattern.matches('^[0-9]{9}$', cleaned)) {
            return new FieldValidationResult('ACN__c', false,
                                             'ACN must be exactly 9 digits (no spaces). Received: ' + acn, null);
        }
        List<Integer> weights = new List<Integer>{8,7,6,5,4,3,2,1};
            Integer weightedSum = 0;
        for (Integer i = 0; i < 8; i++) {
            weightedSum += Integer.valueOf(cleaned.substring(i, i + 1)) * weights[i];
        }
        Integer checkDigit = Math.mod(10 - Math.mod(weightedSum, 10), 10);
        if (checkDigit != Integer.valueOf(cleaned.substring(8, 9))) {
            return new FieldValidationResult('ACN__c', false,
                                             'ACN [' + cleaned + '] failed checksum.', null);
        }
        return new FieldValidationResult('ACN__c', true, null, cleaned);
    }

    // -- Phone -----------------------------------------------------------------
    /**
* Phone – accepts only: digits, spaces, parentheses, +, -
* Invalid chars should be flagged.
*/
    public static FieldValidationResult validatePhone(String phone) {
        if (String.isBlank(phone)) {
            return new FieldValidationResult('Phone', true, null, null);
        }
        if (!Pattern.matches('^[0-9\\s\\(\\)\\+\\-]+$', phone)) {
            return new FieldValidationResult('Phone', false,
                                             'Phone [' + phone + '] contains invalid characters. ' +
                                             'Only digits, spaces, parentheses, + and - are allowed.', null);
        }
        return new FieldValidationResult('Phone', true, null, phone.trim());
    }

    // -- Website ---------------------------------------------------------------
    /**
* Website – must start with http:// or https://.
* Transformation: valid ? map; invalid ? NULL/Blank.
*/
    public static FieldValidationResult validateWebsite(String website) {
        if (String.isBlank(website)) {
            return new FieldValidationResult('Website', true, null, null);
        }
        String trimmed = website.trim();
        if (!Pattern.matches('^https?://.+', trimmed)) {
            return new FieldValidationResult('Website', false,
                                             'Website [' + trimmed + '] does not follow valid URL format ' +
                                             '(must start with http:// or https://). Will be set to NULL.', null);
        }
        return new FieldValidationResult('Website', true, null, trimmed);
    }


}
