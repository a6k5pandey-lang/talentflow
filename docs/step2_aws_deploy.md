# Step 2 on AWS (do this when you're ready, it's optional for now)

The ingestion code already runs on your laptop against a local `lake/` folder. These steps put the same code into AWS.

## 0. Protect yourself from surprise bills (do this first)
1. Create an AWS account at aws.amazon.com (you do this yourself, it needs a card).
2. **Billing → Budgets → Create budget → "Zero spend budget"** or a £5 monthly budget with an email alert.
3. Turn on MFA for the root account, then create an IAM user for daily work and stop using root.
4. Pick one region and stick to it: **eu-west-2 (London)**.

## 1. Create the bucket
S3 → Create bucket → name it `talentflow-lake-<your-initials>` (names are global) → leave **Block all public access** ON → enable default encryption (SSE-S3).

## 2. Create the Lambda
1. Lambda → Create function → name `talentflow-ingest`, runtime **Python 3.12**.
2. Paste the contents of `ingestion/ingest.py` into the code editor (replace `lambda_function.py`), and set **Handler** to `lambda_function.lambda_handler`. No libraries to add: `boto3` is built into Lambda.
3. Configuration → General → timeout **1 minute**, memory **512 MB**.

## 3. Give it only the permissions it needs (least privilege)
Configuration → Permissions → click the role → Add permissions → Create inline policy (JSON):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
    "Resource": "arn:aws:s3:::talentflow-lake-<your-initials>/*"
  }]
}
```

## 4. Trigger it when a file lands
Add trigger → S3 → your bucket → event type **All object create events** → prefix `landing/`.
(The prefix matters: without it, files the Lambda writes to `raw/` would trigger it again.)

## 5. Test it
Upload the generated files into the bucket:
```powershell
aws s3 cp data/raw/greenhouse s3://talentflow-lake-<your-initials>/landing/greenhouse/ --recursive
aws s3 cp data/raw/workday    s3://talentflow-lake-<your-initials>/landing/workday/ --recursive
```
Then check: `raw/` has 9 tables, each with a `_manifest.json`, and **CloudWatch → Log groups → /aws/lambda/talentflow-ingest** shows one `"event": "ingested"` line per file.

Expected cost: pennies, well inside the free tier.

In week 6 you'll replace these console clicks with Terraform, so the whole setup is code.
