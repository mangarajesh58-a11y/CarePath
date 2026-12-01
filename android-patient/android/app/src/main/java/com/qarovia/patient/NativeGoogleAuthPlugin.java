package com.qarovia.patient;

import android.app.Activity;
import android.os.CancellationSignal;
import androidx.annotation.NonNull;
import androidx.credentials.Credential;
import androidx.credentials.CredentialManager;
import androidx.credentials.CredentialManagerCallback;
import androidx.credentials.CustomCredential;
import androidx.credentials.GetCredentialRequest;
import androidx.credentials.GetCredentialResponse;
import androidx.credentials.exceptions.GetCredentialCancellationException;
import androidx.credentials.exceptions.GetCredentialException;
import androidx.credentials.exceptions.NoCredentialException;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.google.android.libraries.identity.googleid.GetGoogleIdOption;
import com.google.android.libraries.identity.googleid.GetSignInWithGoogleOption;
import com.google.android.libraries.identity.googleid.GoogleIdTokenCredential;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;

@CapacitorPlugin(name = "NativeGoogleAuth")
public class NativeGoogleAuthPlugin extends Plugin {

    private final Executor executor = Executors.newSingleThreadExecutor();

    @PluginMethod
    public void signIn(PluginCall call) {
        Activity activity = getActivity();
        if (activity == null || activity.isFinishing()) {
            call.reject("Activity unavailable for Google Sign-In.", "ACTIVITY_UNAVAILABLE");
            return;
        }

        String serverClientId = call.getString("serverClientId");
        if (serverClientId == null || serverClientId.trim().isEmpty()) {
            serverClientId = activity.getString(R.string.google_web_client_id);
        }
        final String resolvedClientId = serverClientId.trim();

        CredentialManager credentialManager = CredentialManager.create(activity);

        GetGoogleIdOption googleIdOption = new GetGoogleIdOption.Builder()
            .setFilterByAuthorizedAccounts(false)
            .setServerClientId(resolvedClientId)
            .setAutoSelectEnabled(false)
            .build();

        GetCredentialRequest request = new GetCredentialRequest.Builder()
            .addCredentialOption(googleIdOption)
            .build();

        activity.runOnUiThread(() -> launchCredentialFlow(credentialManager, activity, request, resolvedClientId, call, true));
    }

    private void launchCredentialFlow(
        CredentialManager credentialManager,
        Activity activity,
        GetCredentialRequest request,
        String resolvedClientId,
        PluginCall call,
        boolean allowExplicitFallback
    ) {
        CancellationSignal cancellationSignal = new CancellationSignal();
        credentialManager.getCredentialAsync(
            activity,
            request,
            cancellationSignal,
            executor,
            new CredentialManagerCallback<GetCredentialResponse, GetCredentialException>() {
                @Override
                public void onResult(@NonNull GetCredentialResponse result) {
                    handleCredentialSuccess(result.getCredential(), call);
                }

                @Override
                public void onError(@NonNull GetCredentialException e) {
                    if (e instanceof GetCredentialCancellationException) {
                        call.reject("Google sign-in cancelled.", "CANCELLED");
                        return;
                    }

                    if (allowExplicitFallback && (e instanceof NoCredentialException)) {
                        GetSignInWithGoogleOption signInWithGoogleOption =
                            new GetSignInWithGoogleOption.Builder(resolvedClientId).build();
                        GetCredentialRequest fallbackRequest = new GetCredentialRequest.Builder()
                            .addCredentialOption(signInWithGoogleOption)
                            .build();
                        activity.runOnUiThread(() ->
                            launchCredentialFlow(credentialManager, activity, fallbackRequest, resolvedClientId, call, false)
                        );
                        return;
                    }

                    if (e instanceof NoCredentialException) {
                        call.reject(
                            "No Google account is configured on this device. Add a Google account in Android Settings and try again.",
                            "NO_CREDENTIAL"
                        );
                        return;
                    }

                    String errMsg = e.getMessage() != null ? e.getMessage() : "Unable to complete Google Sign-In.";
                    call.reject(errMsg, "GOOGLE_SIGNIN_ERROR");
                }
            }
        );
    }

    private void handleCredentialSuccess(Credential credential, PluginCall call) {
        if (credential instanceof CustomCredential &&
            GoogleIdTokenCredential.TYPE_GOOGLE_ID_TOKEN_CREDENTIAL.equals(credential.getType())) {
            try {
                GoogleIdTokenCredential googleIdTokenCredential =
                    GoogleIdTokenCredential.createFrom(credential.getData());

                String idToken = googleIdTokenCredential.getIdToken();
                if (idToken == null || idToken.trim().isEmpty()) {
                    call.reject("Google did not return a valid ID token.", "EMPTY_ID_TOKEN");
                    return;
                }

                JSObject payload = new JSObject();
                payload.put("idToken", idToken);
                payload.put("email", googleIdTokenCredential.getId());
                if (googleIdTokenCredential.getDisplayName() != null) {
                    payload.put("displayName", googleIdTokenCredential.getDisplayName());
                }
                if (googleIdTokenCredential.getProfilePictureUri() != null) {
                    payload.put("profilePicture", googleIdTokenCredential.getProfilePictureUri().toString());
                }
                call.resolve(payload);
            } catch (RuntimeException e) {
                call.reject("Failed to parse Google ID token: " + e.getMessage(), "TOKEN_PARSE_ERROR");
            }
        } else {
            call.reject("Unsupported credential type returned by Google.", "UNSUPPORTED_CREDENTIAL");
        }
    }
}
